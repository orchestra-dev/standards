use rustc_hir::{
    AssignOpKind, BinOpKind, Expr, ExprKind, ItemKind, Node, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt, print::with_no_trimmed_paths};
use rustc_span::def_id::{DefId, LocalDefId};
use rustc_span::sym;

use crate::analysis::{Analysis, Body, Call};

fn reads_only(tcx: TyCtxt<'_>, trait_id: DefId) -> bool {
    let items = tcx.associated_item_def_ids(trait_id);
    !items.is_empty()
        && items.iter().all(|item| {
            if tcx.def_kind(*item) != DefKind::AssocFn || !tcx.associated_item(*item).is_method() {
                return false;
            }
            let signature = tcx.fn_sig(*item).instantiate_identity().skip_binder();
            matches!(signature.inputs(), [receiver]
            if matches!(receiver.kind(), ty::Ref(_, _, rustc_hir::Mutability::Not)))
        })
}

fn domain_type(value: Ty<'_>) -> bool {
    matches!(value.kind(), ty::Adt(adt, args) if adt.did().is_local() && args.is_empty())
}

fn additive(tcx: TyCtxt<'_>, id: DefId) -> bool {
    [tcx.lang_items().add_trait(), tcx.lang_items().sub_trait()]
        .contains(&Some(id))
}

pub(crate) fn arithmetic_call<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    let Some(id) = tcx.trait_of_assoc(call.def) else {
        return;
    };
    if !additive(tcx, id) || expr.span.from_expansion() {
        return;
    }
    let (left, right) = match (call.receiver, call.args) {
        (Some(a), [b]) | (None, [a, b]) => (a, b),
        _ => return,
    };
    if domain_type(body.ty(left))
        && domain_type(body.ty(right))
        && exact_pair(tcx, id, body.ty(left), body.ty(right))
    {
        let op = if Some(id) == tcx.lang_items().add_trait() {
            "+"
        } else {
            "-"
        };
        body.record(expr.span, "domain-arithmetic", format!("Use the `{op}` operator for these domain values. List their exact ordered type paths in Clippy's arithmetic-side-effects-allowed-binary setting"));
    }
}

fn exact_pair<'tcx>(
    tcx: TyCtxt<'tcx>,
    id: DefId,
    left: Ty<'tcx>,
    right: Ty<'tcx>,
) -> bool {
    tcx.non_blanket_impls_for_ty(id, left).any(|imp| {
        let Some(reference) = tcx.impl_opt_trait_ref(imp) else {
            return false;
        };
        let pair = reference.instantiate_identity().skip_norm_wip();
        pair.self_ty() == left && pair.args.type_at(1) == right
    })
}

pub(crate) fn arithmetic_expression(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    let (left, right) = if let ExprKind::Binary(op, a, b) = expr.kind
        && matches!(op.node, BinOpKind::Mul | BinOpKind::Div | BinOpKind::Rem)
    {
        (a, b)
    } else if let ExprKind::AssignOp(op, a, b) = expr.kind
        && matches!(
            op.node,
            AssignOpKind::AddAssign
                | AssignOpKind::SubAssign
                | AssignOpKind::MulAssign
                | AssignOpKind::DivAssign
                | AssignOpKind::RemAssign
        )
    {
        (a, b)
    } else {
        return;
    };
    let lhs = body.ty(left).peel_refs();
    let rhs = body.ty(right).peel_refs();
    let tcx = body.analysis.tcx;
    let items = tcx.lang_items();
    if domain_type(lhs)
        && domain_type(rhs)
        && [items.add_trait(), items.sub_trait()]
            .into_iter()
            .flatten()
            .any(|id| exact_pair(tcx, id, lhs, rhs))
    {
        body.record(expr.span, "domain-arithmetic", "This operand pair permits only `+` and `-`. Name other arithmetic operations explicitly".into());
    }
}

pub(crate) fn declarations(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    tcx.hir_walk_toplevel_module(&mut ObjectTypes(analysis));
    for id in tcx.iter_local_def_id() {
        if tcx.def_kind(id) == DefKind::Trait && reads_only(tcx, id.to_def_id())
        {
            analysis.record((id, tcx.def_span(id)), "construct-item-trait", "when these readings are stable, pass the caller's values in a plain record. Review absent readings, side effects and when each value is read before changing the call".into());
        }
        if matches!(tcx.def_kind(id), DefKind::Impl { of_trait: true })
            && let Some(reference) = tcx.impl_opt_trait_ref(id)
            && let operator = reference.instantiate_identity().skip_norm_wip()
            && additive(tcx, operator.def_id)
            && domain_type(operator.self_ty())
            && domain_type(operator.args.type_at(1))
            && let Some(span) = trait_span(tcx, id)
        {
            analysis.record((id, span), "domain-operator", "Standard addition or subtraction on two concrete local domain types".into());
        }
        if let Some(span) = deref_span(tcx, id) {
            analysis.record((id, span), "impl-trait", "name the borrowed content with an inherent accessor, and call the accessor before using its fields or methods".into());
        }
    }
}

fn trait_span(tcx: TyCtxt<'_>, id: LocalDefId) -> Option<rustc_span::Span> {
    let Node::Item(item) = tcx.hir_node_by_def_id(id) else {
        return None;
    };
    let ItemKind::Impl(implementation) = item.kind else {
        return None;
    };
    Some(implementation.of_trait?.trait_ref.path.span)
}

fn deref_span(tcx: TyCtxt<'_>, id: LocalDefId) -> Option<rustc_span::Span> {
    if !matches!(tcx.def_kind(id), DefKind::Impl { of_trait: true }) {
        return None;
    }
    let trait_id = tcx
        .impl_opt_trait_ref(id)?
        .instantiate_identity()
        .skip_norm_wip()
        .def_id;
    let items = tcx.lang_items();
    if Some(trait_id) == items.deref_trait()
        || Some(trait_id) == items.deref_mut_trait()
    {
        return trait_span(tcx, id);
    }
    None
}

pub(crate) fn body(body: &mut Body<'_, '_>, owner: LocalDefId) {
    let tcx = body.analysis.tcx;
    let def_id = owner.to_def_id();
    if tcx.def_kind(def_id) != DefKind::AssocFn {
        return;
    }
    let Some(implementation) = tcx.impl_of_assoc(def_id) else {
        return;
    };
    let Some(trait_ref) = tcx.impl_opt_trait_ref(implementation) else {
        return;
    };
    if !tcx.is_diagnostic_item(
        sym::From,
        trait_ref.instantiate_identity().skip_norm_wip().def_id,
    ) {
        return;
    }
    crate::wire::forwards_vector(body, owner);
    let item = tcx.hir_body_owned_by(owner);
    let [param] = item.params else { return };
    let PatKind::Binding(_, binding, _, None) = param.pat.kind else {
        return;
    };
    let expression = if let ExprKind::Block(block, _) = item.value.kind
        && block.stmts.is_empty()
    {
        let Some(value) = block.expr else {
            return;
        };
        value
    } else {
        item.value
    };
    let Some(call) = body.call(expression) else {
        return;
    };
    if tcx.trait_of_assoc(call.def).is_some() {
        return;
    }
    let [argument] = call.args else { return };
    let ExprKind::Path(ref arg) = argument.kind else {
        return;
    };
    if body.checked.qpath_res(arg, argument.hir_id) != Res::Local(binding)
        || call.receiver.is_some()
    {
        return;
    }
    let Some(span) =
        implementation.as_local().and_then(|id| trait_span(tcx, id))
    else {
        return;
    };
    let callee = with_no_trimmed_paths!(tcx.def_path_str(call.def));
    body.record(span, "impl-trait", format!("this conversion forwards the unchanged argument. Call `{callee}` directly where callers can use the named operation"));
}

struct ObjectTypes<'a, 'tcx>(&'a mut Analysis<'tcx>);

impl<'tcx> rustc_hir::intravisit::Visitor<'tcx> for ObjectTypes<'_, 'tcx> {
    type NestedFilter = rustc_middle::hir::nested_filter::All;

    fn maybe_tcx(&mut self) -> Self::MaybeTyCtxt {
        self.0.tcx
    }

    fn visit_ty(
        &mut self,
        value: &'tcx rustc_hir::Ty<'tcx, rustc_hir::AmbigArg>,
    ) {
        if let rustc_hir::TyKind::TraitObject([bound], _) = value.kind
            && let Some(definition) = bound.trait_ref.trait_def_id()
            && definition.is_local()
            && reads_only(self.0.tcx, definition)
        {
            self.0.record(
                (value.hir_id.owner.def_id, value.span),
                "dyn",
                "pass the available readings as fields of a plain record when they are stable. Check which readings may be absent, when they are read, and any side effects before changing the call".into(),
            );
        }
        rustc_hir::intravisit::walk_ty(self, value);
    }
}
