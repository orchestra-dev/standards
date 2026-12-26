use rustc_hir::{Expr, ExprKind, HirId, MatchSource, Node, UnOp, def::DefKind};
use rustc_middle::ty;
use rustc_span::Symbol;

use crate::analysis::Body;

fn passes_answer(node: Node<'_>, child: HirId) -> bool {
    if let Node::Block(block) = node {
        return matches!(block.expr, Some(value) if value.hir_id == child);
    }
    if let Node::Arm(arm) = node {
        return arm.body.hir_id == child;
    }
    let Node::Expr(parent) = node else {
        return false;
    };
    if let ExprKind::If(_, yes, Some(no)) = parent.kind {
        return yes.hir_id == child || no.hir_id == child;
    }
    if let ExprKind::Match(_, arms, MatchSource::Normal) = parent.kind {
        return arms.iter().any(|arm| arm.hir_id == child);
    }
    matches!(parent.kind, ExprKind::Block(..))
}

fn returned(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    let tcx = body.analysis.tcx;
    let root = tcx.hir_body_owned_by(body.owner).value;
    let mut child = expr.hir_id;
    for (id, node) in tcx.hir_parent_iter(child) {
        if child == root.hir_id {
            return true;
        }
        if let Node::Expr(parent) = node
            && let ExprKind::Ret(Some(value)) = parent.kind
        {
            return value.hir_id == child;
        }
        if !passes_answer(node, child) {
            return false;
        }
        child = id;
    }
    false
}

fn predicate(body: &Body<'_, '_>) -> bool {
    let tcx = body.analysis.tcx;
    let kind = tcx.def_kind(body.owner);
    if matches!(kind, DefKind::Fn | DefKind::AssocFn) {
        return tcx
            .fn_sig(body.owner)
            .instantiate_identity()
            .skip_binder()
            .output()
            .is_bool();
    }
    if kind == DefKind::Closure {
        let closure = tcx
            .type_of(body.owner)
            .instantiate_identity()
            .skip_norm_wip();
        return matches!(closure.kind(), ty::Closure(_, args)
            if args.as_closure().sig().skip_binder().output().is_bool());
    }
    false
}

fn proof(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<String> {
    if let ExprKind::Unary(UnOp::Not, operand) = expr.kind {
        let input = body.ty(operand);
        if body.checked.type_dependent_def_id(expr.hir_id).is_some() {
            return None;
        }
        if input.is_integral() && input == body.ty(expr) {
            return Some(format!("Primitive integer complement of {input}"));
        }
    }
    if body.ty(expr).is_bool() && predicate(body) && returned(body, expr) {
        return Some("Direct Boolean predicate answer".into());
    }
    None
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let span = expr.span;
    let candidate = if span.from_expansion() {
        let expansion = span.ctxt().outer_expn_data();
        let Some(def) = expansion.macro_def_id else {
            return;
        };
        matches!(expr.kind, ExprKind::Match(..))
            && !expansion.call_site.from_expansion()
            && body
                .analysis
                .tcx
                .is_diagnostic_item(Symbol::intern("matches_macro"), def)
    } else if let ExprKind::Binary(op, ..) = expr.kind {
        if op.node.is_lazy() {
            crate::predicate_inputs::inspect(body, expr, op.node);
        }
        op.node.is_comparison() || op.node.is_lazy()
    } else {
        matches!(
            expr.kind,
            ExprKind::Unary(UnOp::Not, _)
                | ExprKind::Call(..)
                | ExprKind::MethodCall(..)
        )
    };
    if candidate {
        body.analysis.record_unique(
            (body.owner, span),
            "predicate-use",
            proof(body, expr),
        );
    }
}
