use rustc_ast::LitKind;
use rustc_hir::{
    Expr, ExprKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call};

fn derived_key<'tcx>(tcx: TyCtxt<'tcx>, map: Ty<'tcx>, key: Ty<'tcx>) -> bool {
    let ty::Adt(container, args) = map.peel_refs().kind() else {
        return false;
    };
    let id = container.did();
    if id.is_local()
        || tcx.crate_name(id.krate).as_str() != "enum_map"
        || tcx.item_name(id).as_str() != "EnumMap"
        || args.types().next() != Some(key)
    {
        return false;
    }
    tcx.traits(id.krate).iter().copied().any(|item| {
        tcx.item_name(item).as_str() == "Enum" && total_key(tcx, item, key)
    })
}

fn total_key<'tcx>(
    tcx: TyCtxt<'tcx>,
    item: rustc_span::def_id::DefId,
    key: Ty<'tcx>,
) -> bool {
    if matches!(key.kind(), ty::Uint(ty::UintTy::U8) | ty::Bool) {
        return true;
    }
    let ty::Adt(adt, args) = key.kind() else {
        return false;
    };
    if !args.is_empty() || adt.is_union() {
        return false;
    }
    let mut derived = false;
    tcx.for_each_relevant_impl(item, key, |implementation| {
        derived |= tcx.is_automatically_derived(implementation)
            && tcx
                .type_of(implementation)
                .instantiate_identity()
                .skip_norm_wip()
                == key;
    });
    derived
        && adt.all_fields().all(|field| {
            total_key(tcx, item, field.ty(tcx, *args).skip_norm_wip())
        })
}

fn constant_index(
    body: &Body<'_, '_>,
    container: &Expr<'_>,
    key: &Expr<'_>,
) -> Option<bool> {
    let tcx = body.analysis.tcx;
    let ty::Array(_, length) = body.ty(container).peel_refs().kind() else {
        return None;
    };
    let size = length.try_to_target_usize(tcx)?;
    let index = if let ExprKind::Lit(literal) = key.kind
        && let LitKind::Int(value, _) = literal.node
    {
        u64::try_from(value.get()).ok()?
    } else if let ExprKind::Path(ref path) = key.kind
        && let Res::Def(DefKind::Const, id) =
            body.checked.qpath_res(path, key.hir_id)
    {
        tcx.const_eval_poly(id).ok()?.try_to_target_usize(tcx)?
    } else {
        return None;
    };
    Some(index < size)
}

pub(crate) fn index<'tcx>(body: &mut Body<'_, 'tcx>, expr: &Expr<'tcx>) {
    let ExprKind::Index(container, key, _) = expr.kind else {
        return;
    };
    let checked = !expr.span.from_expansion()
        && constant_index(body, container, key) != Some(true)
        && !derived_key(body.analysis.tcx, body.ty(container), body.ty(key));
    if body.analysis.mode == crate::analysis::Mode::Enforce {
        let proof = if checked {
            crate::finite_indices::proven(body, expr, container, key)
        } else {
            None
        };
        body.analysis.index_visit(body.owner, expr.span, proof);
    }
    if checked {
        body.record(expr.span, "construct-expr-index", "this lookup can panic. Use get for partial access or an EnumMap with a total key".into());
    }
}

fn standard(tcx: TyCtxt<'_>, call: &Call<'_>) -> bool {
    !call.def.is_local()
        && matches!(
            tcx.crate_name(call.def.krate).as_str(),
            "core" | "alloc" | "std"
        )
}

fn sides<'tcx>(
    tcx: TyCtxt<'tcx>,
    call: &Call<'tcx>,
) -> Option<[&'tcx Expr<'tcx>; 2]> {
    if !standard(tcx, call)
        || tcx.opt_item_name(call.def)?.as_str() != "zip"
        || call.inherent(tcx, sym::Option, Symbol::intern("zip"))
    {
        return None;
    }
    match (call.receiver, call.args) {
        (Some(left), [right]) | (None, [left, right]) => Some([left, right]),
        _ => None,
    }
}

fn sequence<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> &'tcx Expr<'tcx> {
    let tcx = body.analysis.tcx;
    if let Some(call) = body.call(expr)
        && standard(tcx, &call)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "iter" | "iter_mut" | "into_iter"
        )
        && let Some(value) = call.first()
    {
        return value.peel_borrows();
    }
    expr.peel_borrows()
}

fn length<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<ty::Const<'tcx>> {
    let value = sequence(body, expr);
    if let ty::Array(_, length) = body.ty(value).peel_refs().kind() {
        return Some(*length);
    }
    let call = body.call(value)?;
    let tcx = body.analysis.tcx;
    if let Some(id) = tcx.trait_of_assoc(call.def)
        && tcx.is_diagnostic_item(sym::Iterator, id)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "map" | "copied" | "cloned"
        )
    {
        return length(body, call.first()?);
    }
    let [left, right] = sides(tcx, &call)?;
    let size = length(body, left)?;
    if size == length(body, right)? {
        Some(size)
    } else {
        None
    }
}

fn starts_at_zero(expr: &Expr<'_>) -> bool {
    matches!(expr.kind, ExprKind::Struct(_, [field], _) if matches!(field.expr.kind, ExprKind::Lit(literal) if matches!(literal.node, LitKind::Int(value, _) if value.get() == 0)))
}

pub(crate) fn pairing<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if expr.span.from_expansion() {
        return;
    }
    let Some([left, right]) = sides(body.analysis.tcx, call) else {
        return;
    };
    if length(body, expr).is_some() {
        return;
    }
    let tcx = body.analysis.tcx;
    for (counter, values) in [(left, right), (right, left)] {
        if let Some(limit) =
            crate::admission::narrow_counter(tcx, body.ty(counter))
            && let source = body.ty(sequence(body, values)).peel_refs()
            && (matches!(source.kind(), ty::Slice(_) | ty::Array(..))
                || matches!(source.kind(), ty::Adt(adt,_) if tcx.is_diagnostic_item(sym::Vec, adt.did())))
            && !matches!(length(body, values).and_then(|size| size.try_to_target_usize(tcx)), Some(size) if size < limit && starts_at_zero(counter))
        {
            body.record(expr.span, "narrow-zip-counter", "An open-ended counter can overflow before zip stops. Enumerate the sequence and check each index conversion".into());
        }
    }
    body.record(expr.span, "zip-pairs-by-position", "zip stops at the shorter input. Store related values together or pair arrays of the same length".into());
}
