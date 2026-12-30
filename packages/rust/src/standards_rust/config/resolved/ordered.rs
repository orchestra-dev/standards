use std::collections::HashSet;

use rustc_hir::{
    BinOpKind, Expr, ExprKind,
    def::{CtorKind, DefKind},
};
use rustc_middle::ty::{self, AdtDef, Ty, TyCtxt};
use rustc_span::{
    Span, Symbol,
    def_id::DefId,
    hygiene::{ExpnKind, MacroKind},
    sym,
};

use crate::analysis::{Analysis, Body, Call, iterator};
use crate::proof::{Declaration, SourceProof};

#[derive(Default)]
pub(crate) struct Collections {
    pub(crate) keys: HashSet<DefId>,
    pub(crate) positional: HashSet<DefId>,
}

pub(crate) fn collection<'tcx>(
    tcx: TyCtxt<'tcx>,
    value: Ty<'tcx>,
    name: Symbol,
) -> Option<ty::GenericArgs<'tcx>> {
    let ty::Adt(adt, args) = *value.kind() else {
        return None;
    };
    if tcx.is_diagnostic_item(name, adt.did()) {
        Some(args)
    } else {
        None
    }
}

fn key(ty: Ty<'_>) -> Option<AdtDef<'_>> {
    let ty::Adt(adt, args) = *ty.kind() else {
        return None;
    };
    if args.iter().any(|arg| arg.as_const().is_none()) {
        return None;
    }
    if adt.is_struct()
        && adt.non_enum_variant().ctor.is_none()
        && !adt.non_enum_variant().fields.is_empty()
    {
        return Some(adt);
    }
    if adt.is_enum() && !adt.variants().is_empty() {
        return Some(adt);
    }
    None
}

fn observe<'tcx>(analysis: &mut Analysis<'tcx>, value: Ty<'tcx>) {
    let tcx = analysis.tcx;
    let Some(args) = collection(tcx, value, sym::BTreeMap)
        .or_else(|| collection(tcx, value, Symbol::intern("BTreeSet")))
        .or_else(|| collection(tcx, value, Symbol::intern("BinaryHeap")))
    else {
        return;
    };
    if let Some(adt) = key(args.type_at(0).peel_refs()) {
        let _ = analysis.ordered.keys.insert(adt.did());
    }
}

fn declaration<'tcx>(analysis: &mut Analysis<'tcx>, value: Ty<'tcx>) {
    for ty in value.walk().filter_map(ty::GenericArg::as_type) {
        observe(analysis, ty);
        let ty::Adt(adt, args) = *ty.kind() else {
            continue;
        };
        if analysis.external(adt.did())
            || !args.types().any(|arg| key(arg.peel_refs()).is_some())
        {
            continue;
        }
        for field in adt.all_fields() {
            let field_type = field.ty(analysis.tcx, args).skip_norm_wip();
            observe(analysis, field_type);
        }
    }
}

fn derived<'tcx>(
    tcx: TyCtxt<'tcx>,
    ty: Ty<'tcx>,
    name: Symbol,
) -> Option<Span> {
    let trait_id = tcx.get_diagnostic_item(name)?;
    let implementation =
        tcx.non_blanket_impls_for_ty(trait_id, ty).find(|&id| {
            let Some(reference) = tcx.impl_opt_trait_ref(id) else {
                return false;
            };
            let selected = reference.instantiate_identity().skip_norm_wip();
            selected.self_ty() == ty
                && selected.args.types().all(|arg| arg == ty)
        })?;
    let expansion = tcx.def_span(implementation).ctxt().outer_expn_data();
    let derive = expansion.macro_def_id?;
    let attribute = expansion.parent.expn_data();
    if !tcx.is_automatically_derived(implementation)
        || !matches!(expansion.kind, ExpnKind::Macro(MacroKind::Derive, _))
        || tcx.parent(derive) != tcx.parent(trait_id)
        || tcx.item_name(derive) != name
        || !matches!(
            attribute.kind,
            ExpnKind::Macro(MacroKind::Attr, sym::derive)
        )
        || attribute.call_site.from_expansion()
    {
        return None;
    }
    Some(attribute.call_site)
}

struct Comparison {
    partial: Option<Span>,
    total: Span,
    partial_equality: Option<Span>,
    equality: Option<Span>,
}

impl Comparison {
    fn derived<'tcx>(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> Option<Self> {
        Some(Self {
            total: derived(tcx, ty, sym::Ord)?,
            partial: derived(tcx, ty, sym::PartialOrd),
            partial_equality: derived(tcx, ty, sym::PartialEq),
            equality: derived(tcx, ty, sym::Eq),
        })
    }

    const fn complete(&self) -> bool {
        self.partial.is_some()
            && self.partial_equality.is_some()
            && self.equality.is_some()
    }

    fn attributes(self) -> impl Iterator<Item = Span> {
        std::iter::once(self.total)
            .chain(self.partial.filter(move |span| *span != self.total))
    }
}

pub(crate) fn variant_key<'tcx>(
    tcx: TyCtxt<'tcx>,
    ty: Ty<'tcx>,
) -> Option<DefId> {
    let adt = key(ty)?;
    if adt.is_enum()
        && adt
            .variants()
            .iter()
            .any(|v| v.ctor_kind() == Some(CtorKind::Const))
        && Comparison::derived(tcx, ty)?.complete()
    {
        return Some(adt.did());
    }
    None
}

fn declared_keys(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    for id in tcx.iter_local_def_id() {
        if tcx.def_span(id).from_expansion() {
            continue;
        }
        let kind = tcx.def_kind(id);
        if kind == DefKind::Field {
            declaration(
                analysis,
                tcx.type_of(id).instantiate_identity().skip_norm_wip(),
            );
        }
        if !matches!(kind, DefKind::Fn | DefKind::AssocFn) {
            continue;
        }
        for ty in tcx
            .fn_sig(id)
            .instantiate_identity()
            .skip_binder()
            .inputs_and_output
        {
            declaration(analysis, ty);
        }
    }
}

pub(crate) fn finish(analysis: &mut Analysis<'_>) {
    declared_keys(analysis);
    let tcx = analysis.tcx;
    for id in tcx.iter_local_def_id() {
        if !matches!(tcx.def_kind(id), DefKind::Enum | DefKind::Struct) {
            continue;
        }
        let ty = tcx.type_of(id).instantiate_identity().skip_norm_wip();
        let Some(comparison) = Comparison::derived(tcx, ty) else {
            continue;
        };
        let def = id.to_def_id();
        let eligible = key(ty).is_some() && comparison.complete();
        let ty::Adt(adt, args) = ty.kind() else {
            continue;
        };
        let fields = adt.all_fields().filter_map(|field| {
            let value = field.ty(tcx, *args).skip_norm_wip();
            let inner = collection(tcx, value, sym::Option)
                .map_or(value, |options| options.type_at(0));
            key(inner)
        });
        analysis.ordered.keys.extend(fields.map(AdtDef::did));
        let evidence = if eligible {
            Declaration::of(analysis, def)
        } else {
            None
        };
        for span in comparison.attributes() {
            let proof = evidence
                .as_ref()
                .and_then(|origin| SourceProof::new(tcx, span, origin));
            analysis.prove((id, span), "ordered-key", proof);
            analysis.relate(span, "ordered-key", &[def]);
        }
    }
}

fn selected_key<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) -> Option<Ty<'tcx>> {
    let tcx = body.analysis.tcx;
    let first = call.first()?;
    let input = body.ty(first).peel_refs();
    let name = tcx.opt_item_name(call.def)?;
    if let Some(owner) = tcx.trait_of_assoc(call.def) {
        if tcx.is_diagnostic_item(sym::Ord, owner)
            || tcx.is_diagnostic_item(sym::PartialOrd, owner)
        {
            return Some(input);
        }
        if matches!(name.as_str(), "min" | "max")
            && iterator(body, call).is_some()
        {
            return Some(
                collection(tcx, body.ty(expr), sym::Option)?.type_at(0),
            );
        }
        return None;
    }
    match name.as_str() {
        "sort" | "sort_unstable" => {
            let ty::Slice(item) =
                *body.checked.expr_ty_adjusted(first).peel_refs().kind()
            else {
                return None;
            };
            Some(item)
        }
        "first_key_value" | "last_key_value" | "first_entry" | "last_entry"
        | "first" | "last" | "pop_first" | "pop_last" => {
            let args = collection(tcx, input, sym::BTreeMap).or_else(|| {
                collection(tcx, input, Symbol::intern("BTreeSet"))
            })?;
            Some(args.type_at(0))
        }
        "min" | "max"
            if tcx.parent(call.def)
                == tcx.parent(tcx.get_diagnostic_item(sym::Ord)?) =>
        {
            Some(input)
        }
        _ => None,
    }
}

fn priority<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: Option<&Call<'tcx>>,
) -> Option<Ty<'tcx>> {
    if let ExprKind::Binary(op, left, _) = expr.kind
        && matches!(
            op.node,
            BinOpKind::Lt | BinOpKind::Le | BinOpKind::Gt | BinOpKind::Ge
        )
    {
        return Some(body.ty(left));
    }
    if let ExprKind::Cast(value, _) = expr.kind {
        return Some(body.ty(value));
    }
    selected_key(body, expr, call?)
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: Option<&Call<'tcx>>,
) {
    if expr.span.from_expansion() {
        return;
    }
    observe(body.analysis, body.ty(expr));
    if let Some(value) = priority(body, expr, call)
        && let Some(adt) = key(value.peel_refs())
    {
        if adt.is_enum() {
            let _ = body.analysis.ordered.positional.insert(adt.did());
        } else if !matches!(expr.kind, ExprKind::Cast(..)) {
            let _ = body.analysis.ordered.keys.insert(adt.did());
        }
    }
}
