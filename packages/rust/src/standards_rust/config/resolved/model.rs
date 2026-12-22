use rustc_hir::{
    BinOpKind, Expr, ExprKind, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, IntTy, Ty, TyCtxt, UintTy};
use rustc_span::def_id::DefId;
use rustc_span::{Symbol, sym};
use std::collections::HashMap;

use crate::analysis::{Analysis, Body, Mode};
use crate::enums::grouped;

fn lossless(from: Ty<'_>, to: Ty<'_>) -> bool {
    use IntTy::{I8, I16, I32, I64, I128, Isize};
    use UintTy::{U8, U16, U32, U64, U128, Usize};
    matches!(
        (from.kind(), to.kind()),
        (ty::Uint(U8), ty::Uint(U16 | U32 | U64 | U128 | Usize))
            | (ty::Uint(U16), ty::Uint(U32 | U64 | U128 | Usize))
            | (ty::Uint(U32), ty::Uint(U64 | U128))
            | (ty::Uint(U64), ty::Uint(U128))
            | (
                ty::Uint(U8) | ty::Int(I8),
                ty::Int(I16 | I32 | I64 | I128 | Isize)
            )
            | (ty::Uint(U16) | ty::Int(I16), ty::Int(I32 | I64 | I128))
            | (ty::Uint(U32) | ty::Int(I32), ty::Int(I64 | I128))
            | (ty::Uint(U64) | ty::Int(I64), ty::Int(I128))
    )
}

fn shared_widening<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &Expr<'tcx>,
    value: &Expr<'tcx>,
) -> bool {
    let tcx = body.analysis.tcx;
    let owner = body.owner;
    if tcx.def_kind(owner) != DefKind::Fn
        || !tcx.is_const_fn(owner.to_def_id())
        || !tcx.visibility(owner).is_public()
        || !lossless(body.ty(value), body.ty(expr))
    {
        return false;
    }
    let function = tcx.hir_body_owned_by(owner);
    let [input] = function.params else {
        return false;
    };
    let PatKind::Binding(_, binding, _, None) = input.pat.kind else {
        return false;
    };
    let ExprKind::Path(ref path) = value.kind else {
        return false;
    };
    grouped(function.value).hir_id == expr.hir_id
        && body.checked.qpath_res(path, value.hir_id) == Res::Local(binding)
}

fn family(tcx: TyCtxt<'_>, value: Ty<'_>, name: Symbol) -> bool {
    let ty::Adt(adt, _) = value.peel_refs().kind() else {
        return false;
    };
    let id = adt.did();
    tcx.is_diagnostic_item(name, id)
        || (name == sym::String
            && !id.is_local()
            && tcx.crate_name(id.krate).as_str() == "alloc"
            && tcx.item_name(id) == sym::String)
}

fn field_family(tcx: TyCtxt<'_>, field: DefId, name: Symbol) -> bool {
    let value = tcx.type_of(field).instantiate_identity().skip_norm_wip();
    family(tcx, value, name)
}

pub(crate) fn records(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    for id in tcx.iter_local_def_id() {
        if tcx.def_kind(id) != DefKind::Struct
            || tcx.def_span(id).from_expansion()
        {
            continue;
        }
        let fields = &tcx.adt_def(id).non_enum_variant().fields;
        let count = |name| {
            fields
                .iter()
                .filter(|field| field_family(tcx, field.did, name))
                .count()
        };
        let site = (id, tcx.def_span(id));
        if tcx.sess.opts.test
            && fields.iter().any(|field| {
                field_family(tcx, field.did, sym::Vec)
                    && matches!(
                        field.name.as_str(),
                        "steps" | "frames" | "actions" | "cuts"
                    )
            })
        {
            analysis.record(site, "model-test-sequence", "For a case promising work, decode a nonempty list of steps with each expected result. Preserve a step that expects no effects".into());
        }
        if count(sym::Vec) >= 2 {
            analysis.record(site, "model-parallel-sequences", "Check whether these lists must correspond. Pair related entries on admission and require a nonempty sequence for promised test steps".into());
        }
        if count(sym::Option) >= 2 {
            analysis.record(site, "model-optional-cases", "Can these fields coexist? Move exclusive results into tagged payloads and leave independent effects separate".into());
        }
        if fields.len() == 1
            && count(sym::String) == 1
            && fields
                .iter()
                .all(|field| tcx.visibility(field.did).is_public())
        {
            analysis.record(site, "model-text-identity", "Check whether this public string represents structured data or a reference. Decode a domain value or let the owner resolve a typed name into a private checked reference".into());
        }
    }
}

fn projected<'tcx>(
    body: &Body<'_, 'tcx>,
    arg: &'tcx Expr<'tcx>,
) -> Option<(rustc_hir::HirId, Symbol)> {
    let ExprKind::MethodCall(method, base, [], _) = body.initialized(arg).kind
    else {
        return None;
    };
    let receiver = body.initialized(base.peel_borrows());
    let ExprKind::Path(ref path) = receiver.kind else {
        return None;
    };
    let Res::Local(binding) = body.checked.qpath_res(path, receiver.hir_id)
    else {
        return None;
    };
    let ty::Adt(adt, _) = body.ty(receiver).peel_refs().kind() else {
        return None;
    };
    if adt.is_enum() {
        Some((binding, method.ident.name))
    } else {
        None
    }
}

fn enum_key<'tcx>(body: &Body<'_, 'tcx>, arg: &'tcx Expr<'tcx>) -> bool {
    let ExprKind::Closure(closure) = arg.kind else {
        return false;
    };
    let test = grouped(body.analysis.tcx.hir_body(closure.body).value);
    let ExprKind::Binary(op, left, _) = test.kind else {
        return false;
    };
    op.node == BinOpKind::Eq
        && matches!(body.ty(left).peel_refs().kind(), ty::Adt(adt, _) if adt.is_enum())
}

#[derive(Default)]
pub(crate) struct Arithmetic(HashMap<DefId, (bool, bool)>);

fn arithmetic(body: &mut Body<'_, '_>, method: Symbol, receiver: &Expr<'_>) {
    let tcx = body.analysis.tcx;
    let Some(implementation) = tcx.impl_of_assoc(body.owner.to_def_id()) else {
        return;
    };
    let ty::Adt(record, _) = *tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip()
        .kind()
    else {
        return;
    };
    if !record.is_struct()
        || record.non_enum_variant().fields.len() != 1
        || !body.ty(receiver).is_integral()
    {
        return;
    }
    let flags = body.analysis.arithmetic.0.entry(record.did()).or_default();
    let both = flags.0 && flags.1;
    match method.as_str() {
        "wrapping_sub" | "wrapping_add" => flags.0 = true,
        "saturating_sub" | "saturating_add" => flags.1 = true,
        _ => return,
    }
    if !both && flags.0 && flags.1 {
        body.record(receiver.span, "model-quantity-limits", "This quantity both wraps and saturates. Split distinct behaviors or verify both operations belong to one quantity".into());
    }
}

fn derived_field<'tcx>(
    body: &Body<'_, 'tcx>,
    field: &'tcx Expr<'tcx>,
    value: &'tcx Expr<'tcx>,
) -> bool {
    matches!(field.kind, ExprKind::Field(..))
        && matches!(body.ty(field).kind(), ty::Adt(adt, _) if adt.is_enum())
        && matches!(
            body.initialized(value).kind,
            ExprKind::Match(..) | ExprKind::If(..)
        )
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if expr.span.from_expansion() {
        return;
    }
    if let ExprKind::Cast(value, _) = expr.kind {
        if shared_widening(body, expr, value) {
            body.record(
                expr.span,
                "const-widening",
                "Direct lossless integer widening in a shared constant helper"
                    .into(),
            );
        } else if body.analysis.mode == Mode::Inventory {
            body.record(expr.span, "construct-expr-cast", "Use From or TryFrom. A shared public const helper can directly widen its sole integer parameter without loss".into());
        }
    }
    if body.analysis.mode != Mode::Inventory {
        return;
    }
    if let ExprKind::Binary(op, left, right) = expr.kind
        && matches!(op.node, BinOpKind::Eq | BinOpKind::Ne)
        && (derived_field(body, left, right)
            || derived_field(body, right, left))
    {
        body.record(expr.span, "model-derived-field", "If admission fixes this field from others, derive it after checking the input. Preserve independent observations".into());
    }
    let Some(call) = body.call(expr) else { return };
    let tcx = body.analysis.tcx;
    let name = tcx.opt_item_name(call.def);
    if let (Some(method), Some(receiver)) = (name, call.receiver) {
        if matches!(
            method.as_str(),
            "wrapping_sub"
                | "saturating_sub"
                | "wrapping_add"
                | "saturating_add"
        ) {
            arithmetic(body, method, receiver);
        }
        if method.as_str() == "parse"
            && matches!(receiver.kind, ExprKind::Field(..))
            && (body.ty(receiver).peel_refs().is_str()
                || family(tcx, body.ty(receiver), sym::String))
        {
            body.record(expr.span, "model-encoded-field", "Decode a structured value at the input boundary. Keep names and free text only when text is the value".into());
        }
    }
    if matches!(name, Some(n) if n.as_str() == "find")
        && matches!(tcx.trait_of_assoc(call.def), Some(id) if tcx.is_diagnostic_item(sym::Iterator, id))
        && matches!(call.args.last(), Some(arg) if enum_key(body, arg))
    {
        body.record(expr.span, "model-enum-search", "Use an exhaustive match or keyed data for a single answer per enum key. Keep ordered search when priority decides the answer".into());
    }
    for (index, arg) in call.args.iter().enumerate() {
        if let Some((binding, first)) = projected(body, arg)
            && call
                .args
                .iter()
                .skip(index + 1)
                .filter_map(|other| projected(body, other))
                .any(|(owner, method)| owner == binding && method != first)
        {
            body.record(expr.span, "model-split-choice", "Two arguments read one enum. Pass the choice or a narrower type if the receiver reconstructs it".into());
            break;
        }
    }
}
