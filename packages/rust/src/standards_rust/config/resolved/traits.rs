use rustc_hir::{
    ExprKind, ItemKind, Node, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, TyCtxt, print::with_no_trimmed_paths};
use rustc_span::def_id::{DefId, LocalDefId};
use rustc_span::sym;

use crate::analysis::{Analysis, Body};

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
            && [tcx.lang_items().add_trait(), tcx.lang_items().sub_trait()]
                .contains(&Some(operator.def_id))
            && matches!(operator.self_ty().kind(), ty::Adt(adt, args) if adt.did().is_local() && args.is_empty())
            && matches!(operator.args.type_at(1).kind(), ty::Adt(adt, args) if adt.did().is_local() && args.is_empty())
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
