use rustc_hir::{
    BinOpKind, ByRef, Expr, ExprKind, MatchSource, Node, PatKind, UnOp,
    def::Res,
};
use rustc_middle::ty::{self, TypeckResults, TypingEnv};
use rustc_span::{BytePos, Span, Symbol, source_map::SourceMap, sym};

use crate::analysis::{Body, Call};
use crate::enums::grouped;

fn native_origin<'tcx>(
    checked: &TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> bool {
    if expr.span.from_expansion() || !checked.expr_adjustments(expr).is_empty()
    {
        return false;
    }
    if let ExprKind::Unary(UnOp::Deref, base) = expr.kind {
        return matches!(checked.expr_ty(base).kind(), ty::Ref(..))
            && checked.type_dependent_def_id(expr.hir_id).is_none()
            && native_origin(checked, base);
    }
    if let ExprKind::Block(block, _) = expr.kind {
        return matches!(block.expr, Some(tail) if native_origin(checked, tail));
    }
    if let ExprKind::DropTemps(inner) | ExprKind::Field(inner, _) = expr.kind {
        return native_origin(checked, inner);
    }
    if let ExprKind::Index(base, ..) = expr.kind {
        return checked.type_dependent_def_id(expr.hir_id).is_none()
            && native_origin(checked, base);
    }
    true
}

fn reference_container(tcx: ty::TyCtxt<'_>, value: ty::Ty<'_>) -> bool {
    let ty::Adt(adt, args) = value.peel_refs().kind() else {
        return false;
    };
    (tcx.is_diagnostic_item(sym::Option, adt.did())
        || tcx.is_diagnostic_item(sym::Result, adt.did()))
        && matches!(args.type_at(0).kind(), ty::Ref(..))
}

fn standard_wrapper_method<'tcx>(
    tcx: ty::TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    call: &Call<'tcx>,
    method: Symbol,
) -> bool {
    matches!(call.first(), Some(source) if reference_container(tcx, checked.expr_ty_adjusted(source)))
        && (call.inherent(tcx, sym::Option, method)
            || call.inherent(tcx, sym::Result, method))
}

fn wrapped_reference<'tcx>(
    body: &Body<'_, 'tcx>,
    reference: &'tcx Expr<'tcx>,
) -> bool {
    let tcx = body.analysis.tcx;
    let operand = grouped(reference);
    if let ExprKind::Match(branch, _, MatchSource::TryDesugar(_)) = operand.kind
    {
        let ExprKind::Call(_, [seed]) = branch.kind else {
            return true;
        };
        return reference_container(tcx, body.checked.expr_ty_adjusted(seed));
    }
    let Some(call) = Call::resolved(body.checked, operand) else {
        return false;
    };
    let method = tcx.item_name(call.def);
    matches!(
        method.as_str(),
        "unwrap"
            | "expect"
            | "unwrap_or"
            | "unwrap_or_else"
            | "unwrap_or_default"
            | "unwrap_unchecked"
    ) && standard_wrapper_method(tcx, body.checked, &call, method)
}

fn map_parameter_read<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    reference: &'tcx Expr<'tcx>,
) -> bool {
    let tcx = body.analysis.tcx;
    let closure_body = tcx.hir_body_owned_by(body.owner);
    let tail = grouped(closure_body.value);
    let value = if let ExprKind::Ret(Some(inner)) = tail.kind {
        grouped(inner)
    } else {
        tail
    };
    if value.hir_id != expr.hir_id {
        return false;
    }
    let [parameter] = closure_body.params else {
        return false;
    };
    let PatKind::Binding(_, binding, _, None) = parameter.pat.kind else {
        return false;
    };
    let operand = grouped(reference);
    let ExprKind::Path(ref path) = operand.kind else {
        return false;
    };
    if body.checked.qpath_res(path, operand.hir_id) != Res::Local(binding) {
        return false;
    }
    let Node::Expr(closure) = tcx.parent_hir_node(closure_body.value.hir_id)
    else {
        return false;
    };
    if !matches!(closure.kind, ExprKind::Closure(_)) {
        return false;
    }
    let Node::Expr(parent) = tcx.parent_hir_node(closure.hir_id) else {
        return false;
    };
    let checked = tcx.typeck(parent.hir_id.owner.def_id);
    let Some(call) = Call::resolved(checked, parent) else {
        return false;
    };
    matches!(call.args.last(), Some(arg) if arg.hir_id == closure.hir_id)
        && standard_wrapper_method(tcx, checked, &call, sym::map)
}

fn enclosing_value(parent: &Expr<'_>, child: &Expr<'_>) -> bool {
    if let ExprKind::DropTemps(inner) = parent.kind {
        return inner.hir_id == child.hir_id;
    }
    matches!(parent.kind, ExprKind::Block(block, _) if matches!(block.expr, Some(tail) if tail.hir_id == child.hir_id))
}

fn value_input<'tcx>(
    body: &Body<'_, 'tcx>,
    parent: &'tcx Expr<'tcx>,
    child: &'tcx Expr<'tcx>,
) -> bool {
    if let ExprKind::Closure(closure) = parent.kind {
        return body.analysis.tcx.hir_body(closure.body).value.hir_id
            == child.hir_id;
    }
    if let ExprKind::Assign(_, value, _) | ExprKind::AssignOp(_, _, value) =
        parent.kind
    {
        return value.hir_id == child.hir_id;
    }
    if let ExprKind::Binary(operator, ..) = parent.kind {
        return !matches!(
            operator.node,
            BinOpKind::Eq
                | BinOpKind::Ne
                | BinOpKind::Lt
                | BinOpKind::Le
                | BinOpKind::Gt
                | BinOpKind::Ge
        );
    }
    if let ExprKind::Call(_, args) | ExprKind::MethodCall(_, _, args, _) =
        parent.kind
    {
        return args.iter().any(|arg| arg.hir_id == child.hir_id);
    }
    if let ExprKind::If(condition, ..) = parent.kind {
        return condition.hir_id == child.hir_id;
    }
    matches!(
        parent.kind,
        ExprKind::Ret(_)
            | ExprKind::Array(_)
            | ExprKind::Tup(_)
            | ExprKind::Repeat(..)
            | ExprKind::Struct(..)
            | ExprKind::Unary(UnOp::Not | UnOp::Neg, _)
    )
}

fn direct_value<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let tcx = body.analysis.tcx;
    let mut child = expr;
    for (_, node) in tcx.hir_parent_iter(expr.hir_id) {
        if let Node::Expr(parent) = node
            && !enclosing_value(parent, child)
        {
            return value_input(body, parent, child);
        }
        if let Node::Expr(parent) = node {
            child = parent;
        } else if let Node::ExprField(field) = node {
            return field.expr.hir_id == child.hir_id;
        } else if let Node::LetStmt(local) = node {
            return local.els.is_none()
                && matches!(local.init, Some(init) if init.hir_id == child.hir_id)
                && matches!(local.pat.kind, PatKind::Binding(mode, _, _, None) if mode.0 == ByRef::No);
        } else if !matches!(node, Node::Block(block) if matches!(block.expr, Some(tail) if tail.hir_id == child.hir_id))
        {
            return matches!(
                node,
                Node::Item(_) | Node::ImplItem(_) | Node::TraitItem(_)
            ) && tcx.hir_body_owned_by(body.owner).value.hir_id
                == child.hir_id;
        }
    }
    false
}

fn operator_span(source: &SourceMap, span: Span) -> Option<Span> {
    let snippet = source.span_to_snippet(span).ok()?;
    let operator = snippet.trim_start_matches(['(', ' ', '\t', '\r', '\n']);
    if !operator.starts_with('*') {
        return None;
    }
    let skipped = u32::try_from(snippet.len() - operator.len()).ok()?;
    let start = span.lo() + BytePos(skipped);
    Some(span.with_lo(start).with_hi(start + BytePos(1)))
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let ExprKind::Unary(UnOp::Deref, operand) = expr.kind else {
        return;
    };
    let tcx = body.analysis.tcx;
    if native_origin(body.checked, expr)
        && direct_value(body, expr)
        && tcx.type_is_copy_modulo_regions(
            TypingEnv::non_body_analysis(tcx, body.owner),
            body.ty(expr),
        )
        && !wrapped_reference(body, operand)
        && !map_parameter_read(body, expr, operand)
        && let Some(star) = operator_span(tcx.sess.source_map(), expr.span)
    {
        body.record(
            star,
            "native-copy-read",
            "Direct read of a Copy value through a native reference".into(),
        );
    }
}
