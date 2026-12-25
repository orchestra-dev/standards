use rustc_ast::LitKind;
use rustc_hir::{
    Arm, Expr, ExprKind, HirId, MatchSource, Mutability, StmtKind, UnOp,
    def::{CtorKind, DefKind, Res},
};
use rustc_middle::{
    middle::codegen_fn_attrs::CodegenFnAttrFlags,
    ty::{self, GenericArgs},
};
use rustc_span::def_id::DefId;

use crate::analysis::Body;
use crate::enums::{grouped, unit_enum};

fn copy_value<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let tcx = body.analysis.tcx;
    tcx.type_is_copy_modulo_regions(
        ty::TypingEnv::non_body_analysis(tcx, body.owner),
        body.ty(expr),
    )
}

fn plain_choice<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let ty = body.ty(expr);
    !expr.span.from_expansion()
        && body.immutable_local(expr).is_some()
        && (ty.is_integral()
            || matches!(ty.kind(), ty::Bool | ty::Char)
            || unit_enum(ty).is_some() && copy_value(body, expr))
}

#[derive(PartialEq)]
enum Input<'tcx> {
    Local(HirId),
    Constant(DefId, GenericArgs<'tcx>),
    Literal(LitKind),
    Negative(LitKind),
}

fn input<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<Input<'tcx>> {
    if expr.span.from_expansion() {
        return None;
    }
    if let ExprKind::Lit(literal) = expr.kind {
        return Some(Input::Literal(literal.node));
    }
    if let ExprKind::Unary(UnOp::Neg, value) = expr.kind
        && let ExprKind::Lit(literal) = value.kind
    {
        return Some(Input::Negative(literal.node));
    }
    let ExprKind::Path(ref path) = expr.kind else {
        return None;
    };
    let resolved = body.checked.qpath_res(path, expr.hir_id);
    if let Res::Local(id) = resolved {
        return Some(Input::Local(id));
    }
    let Res::Def(
        DefKind::Const
        | DefKind::AssocConst
        | DefKind::Ctor(_, CtorKind::Const),
        id,
    ) = resolved
    else {
        return None;
    };
    Some(Input::Constant(id, body.checked.node_args(expr.hir_id)))
}

struct Update<'tcx> {
    receiver: HirId,
    method: DefId,
    generics: GenericArgs<'tcx>,
    args: &'tcx [Expr<'tcx>],
}

fn update<'tcx>(
    body: &Body<'_, 'tcx>,
    arm: &'tcx Arm<'tcx>,
) -> Option<Update<'tcx>> {
    if arm.guard.is_some() || arm.body.span.from_expansion() {
        return None;
    }
    let value = grouped(arm.body);
    let expr = if let ExprKind::Block(block, None) = value.kind
        && block.expr.is_none()
        && let [statement] = block.stmts
        && let StmtKind::Semi(call) = statement.kind
    {
        grouped(call)
    } else {
        value
    };
    if expr.span.from_expansion() {
        return None;
    }
    let call = body.call(expr)?;
    let receiver = call.receiver?;
    let tcx = body.analysis.tcx;
    if tcx.trait_of_assoc(call.def).is_some()
        || tcx
            .codegen_fn_attrs(call.def)
            .flags
            .contains(CodegenFnAttrFlags::TRACK_CALLER)
    {
        return None;
    }
    let Input::Local(binding) = input(body, receiver)? else {
        return None;
    };
    let ty::Ref(_, _, Mutability::Mut) =
        body.checked.expr_ty_adjusted(receiver).kind()
    else {
        return None;
    };
    Some(Update {
        receiver: binding,
        method: call.def,
        generics: body.checked.node_args(expr.hir_id),
        args: call.args,
    })
}

fn compare<'tcx>(
    body: &Body<'_, 'tcx>,
    base: &Update<'tcx>,
    other: &Update<'tcx>,
    changed: &mut Option<usize>,
) -> Option<()> {
    if other.method != base.method
        || other.receiver != base.receiver
        || other.generics != base.generics
        || other.args.len() != base.args.len()
    {
        return None;
    }
    for (index, (left, right)) in base.args.iter().zip(other.args).enumerate() {
        let original = input(body, left)?;
        let candidate = input(body, right)?;
        if original == candidate {
            continue;
        }
        if matches!(original, Input::Local(_))
            || matches!(candidate, Input::Local(_))
            || body.ty(left) != body.ty(right)
            || body.ty(left) != body.checked.expr_ty_adjusted(left)
            || body.ty(right) != body.checked.expr_ty_adjusted(right)
            || !copy_value(body, left)
            || matches!(*changed, Some(prior) if prior != index)
        {
            return None;
        }
        *changed = Some(index);
    }
    Some(())
}

fn selected<'tcx>(
    body: &Body<'_, 'tcx>,
    arms: &'tcx [Arm<'tcx>],
) -> Option<(DefId, usize)> {
    let (first, rest) = arms.split_first()?;
    let base = update(body, first)?;
    let mut changed = None;
    for arm in rest {
        let other = update(body, arm)?;
        compare(body, &base, &other, &mut changed)?;
    }
    Some((base.method, changed?))
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let ExprKind::Match(subject, arms, MatchSource::Normal) = expr.kind else {
        return;
    };
    if expr.span.from_expansion() {
        return;
    }
    let choice = if plain_choice(body, subject) {
        selected(body, arms)
    } else {
        None
    };
    let message = choice.map(|(method, index)| {
        let name = body.analysis.tcx.item_name(method);
        let position = index + 1;
        format!("Use the match to select argument {position}, then call `{name}` once")
    });
    body.analysis.record_unique(
        (body.owner, expr.span),
        "select-before-call",
        message,
    );
}
