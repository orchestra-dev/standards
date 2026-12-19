use rustc_ast::LitKind;
use rustc_hir::{Expr, ExprKind};
use rustc_span::sym;

use crate::analysis::Body;

fn converted<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> Option<&'tcx Expr<'tcx>> {
    if let ExprKind::Cast(source, _) = expr.kind {
        return Some(source);
    }
    let call = body.call(expr)?;
    let tcx = body.analysis.tcx;
    let trait_id = tcx.trait_of_assoc(call.def)?;
    if tcx.is_diagnostic_item(sym::From, trait_id) || tcx.is_diagnostic_item(sym::Into, trait_id) {
        return call.first();
    }
    None
}

fn small_literal<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> Option<u128> {
    let expr = body.initialized(expr);
    if let ExprKind::Lit(literal) = expr.kind
        && let LitKind::Int(value, _) = literal.node
    {
        return Some(value.get());
    }
    let source = converted(body, expr)?;
    if body.ty(source).is_integral() && body.ty(expr).is_integral() {
        return small_literal(body, source);
    }
    None
}

fn two_cases<'tcx>(
    body: &Body<'_, 'tcx>,
    first: &'tcx Expr<'tcx>,
    second: &'tcx Expr<'tcx>,
) -> bool {
    matches!(
        (small_literal(body, first), small_literal(body, second)),
        (Some(0), Some(1)) | (Some(1), Some(0)),
    )
}

fn choice<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let expr = body.initialized(expr);
    if !body.ty(expr).is_integral() {
        return false;
    }
    match expr.kind {
        ExprKind::If(_, yes, Some(no)) => two_cases(body, yes, no),
        ExprKind::Match(_, arms, _) => {
            let choices = arms.iter().map(|arm| small_literal(body, arm.body));
            choices.clone().all(|value| matches!(value, Some(0 | 1)))
                && choices.clone().any(|value| value == Some(0))
                && choices.clone().any(|value| value == Some(1))
        }
        _ => converted(body, expr)
            .is_some_and(|source| body.ty(source).is_bool() || choice(body, source)),
    }
}

fn write<'tcx>(body: &mut Body<'_, 'tcx>, value: &'tcx Expr<'tcx>, field: rustc_span::Ident) {
    if choice(body, value) {
        body.record(field.span, "numeric-choice", format!(
            "`{}` stores a two-way choice as 0 or 1. Store an enum that names the two readings and encode that case when writing it out",
            field.name
        ));
    }
}

pub fn expression<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    match expr.kind {
        ExprKind::Struct(_, fields, _) => {
            for field in fields {
                write(body, field.expr, field.ident);
            }
        }
        ExprKind::Assign(target, value, _) => {
            if let ExprKind::Field(_, field) = target.kind {
                write(body, value, field);
            }
        }
        _ => {}
    }
}
