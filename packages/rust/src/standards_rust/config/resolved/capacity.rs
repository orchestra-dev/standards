use rustc_ast::LitKind;
use rustc_hir::{
    BinOpKind, Expr, ExprKind, HirId, PatKind, StmtKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt, TypeckResults};
use rustc_span::{def_id::DefId, sym};

use crate::analysis::{Body, Call, iterator};
use crate::enums::grouped;

#[derive(PartialEq, Eq)]
enum Limit {
    Named(DefId),
    Literal(u128),
}

fn limit(checked: &TypeckResults<'_>, expr: &Expr<'_>) -> Option<Limit> {
    if let ExprKind::Path(ref path) = expr.kind
        && let Res::Def(DefKind::Const | DefKind::ConstParam, id) =
            checked.qpath_res(path, expr.hir_id)
    {
        return Some(Limit::Named(id));
    }
    if let ExprKind::Lit(lit) = expr.kind
        && let LitKind::Int(value, _) = lit.node
    {
        return Some(Limit::Literal(value.get()));
    }
    None
}

const fn argument(function: &rustc_hir::Body<'_>) -> Option<HirId> {
    let [param] = function.params else {
        return None;
    };
    let PatKind::Binding(_, id, _, None) = param.pat.kind else {
        return None;
    };
    Some(id)
}

fn rejection<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<()> {
    let value = if let ExprKind::Ret(Some(inner)) = expr.kind {
        inner
    } else {
        expr
    };
    let path_expr = if let ExprKind::Call(callee, [_]) = value.kind {
        callee
    } else {
        value
    };
    let ExprKind::Path(ref path) = path_expr.kind else {
        return None;
    };
    let Res::Def(DefKind::Ctor(..), id) =
        checked.qpath_res(path, path_expr.hir_id)
    else {
        return None;
    };
    let variant = tcx.opt_parent(id);
    if tcx.lang_items().option_none_variant() == variant
        || tcx.lang_items().result_err_variant() == variant
    {
        Some(())
    } else {
        None
    }
}

const fn guard<'tcx>(
    expr: &'tcx Expr<'tcx>,
) -> Option<(&'tcx Expr<'tcx>, &'tcx Expr<'tcx>)> {
    let value = grouped(expr);
    let branch = if let ExprKind::Block(block, _) = value.kind
        && let [stmt] = block.stmts
        && let StmtKind::Expr(first) | StmtKind::Semi(first) = stmt.kind
    {
        first
    } else {
        value
    };
    let ExprKind::If(condition, fail, _) = branch.kind else {
        return None;
    };
    let refused = grouped(fail);
    if let ExprKind::Block(block, _) = refused.kind
        && let [stmt] = block.stmts
        && let StmtKind::Semi(exit) = stmt.kind
        && matches!(exit.kind, ExprKind::Ret(_))
    {
        return Some((grouped(condition), exit));
    }
    if matches!(value.kind, ExprKind::If(..))
        || matches!(refused.kind, ExprKind::Ret(_))
    {
        Some((grouped(condition), refused))
    } else {
        None
    }
}

fn checked_limit<'tcx>(
    tcx: TyCtxt<'tcx>,
    method: DefId,
    target: Ty<'tcx>,
    storage: Ty<'tcx>,
) -> Option<Limit> {
    if tcx.def_kind(method) != DefKind::AssocFn
        || tcx.def_span(method).from_expansion()
    {
        return None;
    }
    let signature = tcx.fn_sig(method).instantiate_identity().skip_binder();
    let ty::Adt(result, args) = signature.output().kind() else {
        return None;
    };
    if signature.inputs() != [storage]
        || !(tcx.is_diagnostic_item(sym::Option, result.did())
            || tcx.is_diagnostic_item(sym::Result, result.did()))
        || args.type_at(0) != target
    {
        return None;
    }
    let local = method.as_local()?;
    if !tcx.has_typeck_results(local) {
        return None;
    }
    let function = tcx.hir_body_owned_by(local);
    let (condition, fail) = guard(function.value)?;
    let ExprKind::Binary(op, left, right) = condition.kind else {
        return None;
    };
    let (length, bound) = if op.node == BinOpKind::Gt {
        (left, right)
    } else if op.node == BinOpKind::Lt {
        (right, left)
    } else {
        return None;
    };
    let checked = tcx.typeck_body(function.id());
    let call = Call::resolved(checked, length)?;
    let input = call.first()?;
    let ExprKind::Path(ref path) = input.kind else {
        return None;
    };
    if !call.inherent(tcx, sym::Vec, sym::len)
        || checked.qpath_res(path, input.hir_id)
            != Res::Local(argument(function)?)
    {
        return None;
    }
    rejection(tcx, checked, fail)?;
    limit(checked, bound)
}

fn truncated<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<(Limit, Ty<'tcx>)> {
    let tcx = body.analysis.tcx;
    let ty::Adt(adt, _) = body.ty(expr).kind() else {
        return None;
    };
    let wrapper = body.call(expr)?;
    if !adt.is_struct()
        || !matches!(tcx.def_kind(wrapper.def), DefKind::Ctor(..))
        || tcx.parent(wrapper.def) != adt.did()
    {
        return None;
    }
    let [storage] = wrapper.args else {
        return None;
    };
    let collect = body.call(storage)?;
    let take = body.call(collect.first()?)?;
    if !matches!(body.ty(storage).kind(), ty::Adt(list, _) if tcx.is_diagnostic_item(sym::Vec, list.did()))
        || iterator(body, &collect)?.as_str() != "collect"
        || iterator(body, &take)?.as_str() != "take"
    {
        return None;
    }
    let source = take.first()?;
    let input = if let Some(convert) = body.call(source) {
        if Some(convert.def) != tcx.lang_items().into_iter_fn() {
            return None;
        }
        convert.first()?
    } else {
        source
    };
    if body.immutable_local(input)?
        != argument(tcx.hir_body_owned_by(body.owner))?
        || !(matches!(body.ty(input).kind(), ty::Param(_))
            || body.ty(input) == body.ty(storage))
    {
        return None;
    }
    Some((limit(body.checked, take.args.last()?)?, body.ty(storage)))
}

pub(crate) fn constructor(body: &mut Body<'_, '_>) {
    let tcx = body.analysis.tcx;
    let id = body.owner.to_def_id();
    if tcx.def_kind(id) != DefKind::AssocFn
        || !tcx.visibility(id).is_public()
        || tcx.def_span(id).from_expansion()
        || tcx
            .item_name(id)
            .as_str()
            .split('_')
            .any(|part| matches!(part, "truncated" | "truncate" | "truncating"))
    {
        return;
    }
    let expr = grouped(tcx.hir_body_owned_by(body.owner).value);
    if !expr.span.from_expansion()
        && let Some((capacity, storage)) = truncated(body, expr)
        && let Some(implementation) = tcx.impl_of_assoc(id)
        && tcx.impl_opt_trait_ref(implementation).is_none()
        && body.ty(expr)
            == tcx
                .type_of(implementation)
                .instantiate_identity()
                .skip_norm_wip()
        && tcx
            .associated_item_def_ids(implementation)
            .iter()
            .any(|&method| {
                checked_limit(tcx, method, body.ty(expr), storage).as_ref()
                    == Some(&capacity)
            })
    {
        body.record(expr.span, "bounded-truncation", "This constructor silently discards input past the limit another constructor checks. Read one extra item and reject excess through the checked constructor. Name deliberate truncation explicitly".into());
    }
}
