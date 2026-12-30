use rustc_hir::{Node, def::DefKind};

use crate::analysis::Analysis;

pub(crate) fn declarations(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    let items = tcx.hir_crate_items(()).definitions();
    let fields = tcx
        .iter_local_def_id()
        .filter(|&id| tcx.def_kind(id) == DefKind::Field);
    for id in items.chain(fields) {
        let node = tcx.hir_node_by_def_id(id);
        let restriction = if let Node::Item(item) = node {
            Some(item.vis_span)
        } else if let Node::ForeignItem(item) = node {
            Some(item.vis_span)
        } else if let Node::ImplItem(item) = node {
            item.vis_span()
        } else if let Node::Field(field) = node {
            Some(field.vis_span)
        } else {
            None
        };
        let Some(span) = restriction.filter(|candidate| {
            !candidate.is_empty() && !candidate.from_expansion()
        }) else {
            continue;
        };
        let rustc_middle::ty::Visibility::Restricted(module) =
            tcx.visibility(id)
        else {
            continue;
        };
        if module.is_top_level_module()
            && let Ok(written) = tcx.sess.source_map().span_to_snippet(span)
            && matches!(
                written
                    .split(['(', ')'])
                    .nth(1)
                    .and_then(|inner| inner.split_whitespace().next()),
                Some("super" | "in")
            )
        {
            analysis.record(
                (id, span),
                "vis-crate",
                "Use pub(crate) for this restriction to the crate root".into(),
            );
        }
    }
}
