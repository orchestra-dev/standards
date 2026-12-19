use rustc_ast::LitKind;
use rustc_hir::{Expr, ExprKind, HirId, PatKind, def::Res};
use rustc_middle::ty::{self, TyCtxt, TypeckResults};
use rustc_span::{Span, Symbol, def_id::DefId, sym};

use crate::analysis::{Body, Call};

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

fn write<'tcx>(body: &mut Body<'_, 'tcx>, value: &'tcx Expr<'tcx>, name: Symbol, span: Span) {
    if choice(body, value) {
        body.record(span, "numeric-choice", format!(
            "`{name}` stores a two-way choice as 0 or 1. Store an enum that names the two readings and encode that case when writing it out",
        ));
    }
}

fn bytes_operation(tcx: TyCtxt<'_>, def: DefId) -> bool {
    let Some(implementation) = tcx.impl_of_assoc(def) else {
        return false;
    };
    if tcx.impl_opt_trait_ref(implementation).is_some() {
        return false;
    }
    let receiver = tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip();
    let name = tcx.item_name(def);
    match receiver.kind() {
        ty::Int(_) | ty::Uint(_) => {
            tcx.get_diagnostic_item(sym::Result)
                .is_some_and(|result| result.krate == def.krate)
                && matches!(name.as_str(), "to_ne_bytes" | "to_le_bytes" | "to_be_bytes")
        }
        ty::Slice(_) => {
            tcx.get_diagnostic_item(sym::Vec)
                .is_some_and(|vector| vector.krate == def.krate)
                && name.as_str() == "to_vec"
        }
        _ => false,
    }
}

fn forwarded(tcx: TyCtxt<'_>, checked: &TypeckResults<'_>, expr: &Expr<'_>) -> Option<HirId> {
    let expr = expr.peel_blocks().peel_drop_temps();
    match expr.kind {
        ExprKind::Path(ref path) => {
            let Res::Local(local) = checked.qpath_res(path, expr.hir_id) else {
                return None;
            };
            Some(local)
        }
        ExprKind::MethodCall(_, receiver, [], _) => {
            let operation = checked.type_dependent_def_id(expr.hir_id)?;
            if bytes_operation(tcx, operation) {
                return forwarded(tcx, checked, receiver);
            }
            None
        }
        _ => None,
    }
}

pub fn operation<'tcx>(body: &mut Body<'_, 'tcx>, call: &Call<'tcx>) {
    let tcx = body.analysis.tcx;
    let Some(definition) = call.def.as_local() else {
        return;
    };
    let Some(callee) = tcx.hir_maybe_body_owned_by(definition) else {
        return;
    };
    let ExprKind::Struct(_, fields, _) = callee.value.peel_blocks().kind else {
        return;
    };
    let checked = tcx.typeck_body(callee.id());
    for (argument, parameter) in call
        .receiver
        .into_iter()
        .chain(call.args)
        .zip(callee.params)
    {
        if !body.ty(argument).is_integral() {
            continue;
        }
        let PatKind::Binding(_, binding, _, None) = parameter.pat.kind else {
            continue;
        };
        if let Some(field) = fields
            .iter()
            .find(|field| forwarded(tcx, checked, field.expr) == Some(binding))
        {
            write(body, argument, field.ident.name, argument.span);
        }
    }
}

pub fn expression<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    match expr.kind {
        ExprKind::Struct(_, fields, _) => {
            for field in fields {
                write(body, field.expr, field.ident.name, field.ident.span);
            }
        }
        ExprKind::Assign(target, value, _) => {
            if let ExprKind::Field(_, field) = target.kind {
                write(body, value, field.name, field.span);
            }
        }
        _ => {}
    }
}
