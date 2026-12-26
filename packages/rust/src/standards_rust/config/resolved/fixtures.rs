extern crate rustc_attr_ir;

use std::collections::HashSet;

use rustc_attr_ir::find_attr;
use rustc_hir::{Expr, ExprKind, MatchSource, StmtKind, def::DefKind};
use rustc_middle::ty::{self, TyCtxt};
use rustc_span::{Span, Symbol, def_id::DefId, sym};

use crate::analysis::{Body, iterator};
use crate::enums::grouped;

pub(crate) type Tests = HashSet<(DefId, Symbol)>;

pub(crate) fn entries(tcx: TyCtxt<'_>) -> Tests {
    tcx.iter_local_def_id()
        .filter(|&id| {
            matches!(tcx.def_kind(id), DefKind::Static { .. })
                && find_attr!(tcx, id, RustcTestMarker(..))
        })
        .map(|id| (tcx.parent(id.to_def_id()), tcx.item_name(id.to_def_id())))
        .collect()
}

pub(crate) fn decoder(tcx: TyCtxt<'_>, def: DefId) -> bool {
    let Some(name) = tcx.opt_item_name(def) else {
        return false;
    };
    !def.is_local()
        && matches!(
            (tcx.crate_name(def.krate).as_str(), name.as_str()),
            ("toml", "from_str") | ("vector_file", "load" | "load_vectors")
        )
}

fn suite<'tcx>(body: &Body<'_, 'tcx>, base: &'tcx Expr<'tcx>) -> Option<()> {
    let tcx = body.analysis.tcx;
    let init = body.initialized(base);
    let read = if let ExprKind::Match(input, _, MatchSource::TryDesugar(_)) =
        init.kind
    {
        body.call(input)?.first()?
    } else {
        let call = body.call(init)?;
        if !call.inherent(tcx, sym::Result, Symbol::intern("unwrap"))
            && !call.inherent(tcx, sym::Result, Symbol::intern("expect"))
        {
            return None;
        }
        call.first()?
    };
    if read.span.from_expansion() || !decoder(tcx, body.call(read)?.def) {
        return None;
    }
    Some(())
}

fn cases<'tcx>(body: &Body<'_, 'tcx>, input: &'tcx Expr<'tcx>) -> Option<Span> {
    let tcx = body.analysis.tcx;
    let mut value = body.call(input)?.first()?;
    while let Some(call) = body.call(value) {
        let numbered = matches!(iterator(body, &call), Some(name) if name.as_str() == "enumerate");
        let iterated = matches!(tcx.opt_item_name(call.def), Some(name) if name.as_str() == "iter")
            && tcx.trait_of_assoc(call.def).is_none()
            && body
                .checked
                .expr_ty_adjusted(call.first()?)
                .peel_refs()
                .is_slice();
        if !numbered && !iterated {
            return None;
        }
        value = call.first()?;
    }
    let field = value.peel_borrows();
    let ExprKind::Field(base, _) = field.kind else {
        return None;
    };
    let ty::Adt(adt, args) = body.ty(field).kind() else {
        return None;
    };
    if !tcx.is_diagnostic_item(sym::Vec, adt.did())
        || !matches!(args.type_at(0).kind(), ty::Adt(row, _) if row.did().is_local() && row.is_struct())
        || field.span.from_expansion()
        || body.ty(base).peel_refs()
            != body.checked.expr_ty_adjusted(base).peel_refs()
    {
        return None;
    }
    suite(body, base)?;
    Some(field.span)
}

fn only_loop<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let tcx = body.analysis.tcx;
    let root = tcx.hir_body_owned_by(body.owner).value;
    let ExprKind::Block(block, _) = root.kind else {
        return false;
    };
    let mut statements =
        block.stmts.iter().filter_map(|stmt| match stmt.kind {
            StmtKind::Expr(value) | StmtKind::Semi(value) => Some(value),
            StmtKind::Let(_) | StmtKind::Item(_) => None,
        });
    let selected = statements.next().or(block.expr);
    if statements.next().is_some()
        || !matches!(selected, Some(value) if grouped(value).hir_id == expr.hir_id)
    {
        return false;
    }
    let Some(tail) = block.expr else { return true };
    if grouped(tail).hir_id == expr.hir_id {
        return true;
    }
    let Some(ok) = body.call(tail) else {
        return false;
    };
    tcx.opt_parent(ok.def) == tcx.lang_items().result_ok_variant()
        && matches!(ok.args, [value] if matches!(value.kind, ExprKind::Tup([])))
}

pub(crate) fn inspect<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    let tcx = body.analysis.tcx;
    let owner = body.owner.to_def_id();
    if let ExprKind::Match(input, _, MatchSource::ForLoopDesugar) = expr.kind
        && tcx.def_kind(owner) == DefKind::Fn
        && body
            .analysis
            .tests
            .contains(&(tcx.parent(owner), tcx.item_name(owner)))
        && only_loop(body, expr)
        && let Some(span) = cases(body, input)
    {
        body.record(span, "model-test-sequence", "An empty decoded list skips this test's only case loop. Try an empty suite and a wrong answer. Require cases at admission when the suite promises work, and keep empty expected outputs valid".into());
    }
}
