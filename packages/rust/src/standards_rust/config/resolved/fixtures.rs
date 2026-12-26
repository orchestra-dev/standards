extern crate rustc_attr_ir;

use std::{collections::HashSet, ops::ControlFlow};

use rustc_attr_ir::find_attr;
use rustc_hir::{
    BinOpKind, Expr, ExprKind, MatchSource, StmtKind, UnOp,
    def::DefKind,
    intravisit::{self, Visitor},
};
use rustc_middle::ty::{
    self, TyCtxt, TypeckResults, print::with_no_trimmed_paths,
};
use rustc_span::{Span, Symbol, def_id::DefId, sym};

use crate::analysis::{Body, Call, iterator};
use crate::enums::grouped;

pub(crate) type Tests = HashSet<(DefId, Symbol)>;

pub(crate) fn entries(tcx: TyCtxt<'_>) -> Tests {
    if !tcx.sess.opts.test {
        return Tests::new();
    }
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

fn test(body: &Body<'_, '_>) -> bool {
    let tcx = body.analysis.tcx;
    let owner = body.owner.to_def_id();
    tcx.def_kind(owner) == DefKind::Fn
        && body
            .analysis
            .tests
            .contains(&(tcx.parent(owner), tcx.item_name(owner)))
}

fn ok_unit<'tcx>(body: &Body<'_, 'tcx>, value: &'tcx Expr<'tcx>) -> bool {
    let tcx = body.analysis.tcx;
    let Some(ok) = body.call(value) else {
        return false;
    };
    tcx.opt_parent(ok.def) == tcx.lang_items().result_ok_variant()
        && matches!(ok.args, [unit] if matches!(unit.kind, ExprKind::Tup([])))
}

fn successful_return<'tcx>(
    body: &Body<'_, 'tcx>,
    branch: &'tcx Expr<'tcx>,
) -> bool {
    let ExprKind::Block(block, None) = branch.kind else {
        return false;
    };
    let exit = match (block.stmts, block.expr) {
        ([], Some(tail)) => tail,
        ([stmt], None) if let StmtKind::Semi(value) = stmt.kind => value,
        _ => return false,
    };
    if exit.span.from_expansion() {
        return false;
    }
    let ExprKind::Ret(result) = exit.kind else {
        return false;
    };
    match result {
        None => true,
        Some(value) => {
            matches!(value.kind, ExprKind::Tup([])) || ok_unit(body, value)
        }
    }
}

fn absent<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let check = body.initialized(grouped(expr));
    let ExprKind::Unary(UnOp::Not, value) = check.kind else {
        return false;
    };
    let predicate = body.initialized(value);
    if check.span.from_expansion() || predicate.span.from_expansion() {
        return false;
    }
    let Some(call) = body.call(predicate) else {
        return false;
    };
    ["is_file", "is_dir", "exists"].into_iter().any(|name| {
        call.inherent(
            body.analysis.tcx,
            Symbol::intern("Path"),
            Symbol::intern(name),
        )
    })
}

fn missing_input<'tcx>(
    body: &Body<'_, 'tcx>,
    condition: &'tcx Expr<'tcx>,
) -> bool {
    let input = body.initialized(grouped(condition));
    if input.span.from_expansion() {
        return false;
    }
    if let ExprKind::Binary(op, left, right) = input.kind {
        return matches!(op.node, BinOpKind::And | BinOpKind::Or)
            && absent(body, left)
            && absent(body, right);
    }
    absent(body, input)
}

fn reads_input(tcx: TyCtxt<'_>, def: DefId) -> bool {
    let Some(file) = tcx.get_diagnostic_item(Symbol::intern("File")) else {
        return false;
    };
    def.krate == file.krate
        && matches!(
            with_no_trimmed_paths!(tcx.def_path_str(def)).as_str(),
            "std::fs::read"
                | "std::fs::read_to_string"
                | "std::fs::read_dir"
                | "std::fs::File::open"
                | "std::path::Path::read_dir"
        )
}

struct InputRead<'tcx> {
    tcx: TyCtxt<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
}

impl<'tcx> Visitor<'tcx> for InputRead<'tcx> {
    type Result = ControlFlow<()>;

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) -> Self::Result {
        if !expr.span.from_expansion()
            && let Some(call) = Call::resolved(self.checked, expr)
            && reads_input(self.tcx, call.def)
        {
            return ControlFlow::Break(());
        }
        intravisit::walk_expr(self, expr)
    }
}

pub(crate) fn required<'tcx>(
    body: &mut Body<'_, 'tcx>,
    root: &'tcx Expr<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if body.analysis.tests.is_empty()
        || !test(body)
        || find_attr!(tcx, body.owner, ShouldPanic { .. })
    {
        return;
    }
    let ExprKind::Block(block, _) = root.kind else {
        return;
    };
    let mut reads = InputRead {
        tcx,
        checked: body.checked,
    };
    let before_read = if matches!(block.expr, Some(tail) if reads.visit_expr(tail).is_break())
    {
        block.stmts
    } else if let Some(index) = block
        .stmts
        .iter()
        .rposition(|stmt| reads.visit_stmt(stmt).is_break())
    {
        &block.stmts[..index]
    } else {
        return;
    };
    for stmt in before_read {
        if let StmtKind::Expr(guard) | StmtKind::Semi(guard) = stmt.kind
            && let ExprKind::If(condition, branch, None) = guard.kind
            && !guard.span.from_expansion()
            && successful_return(body, branch)
            && missing_input(body, condition)
        {
            body.record(guard.span, "required-fixture", "This test can return success before reading its inputs when a path check fails".into());
        }
    }
}

fn only_loop<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let root = body.analysis.tcx.hir_body_owned_by(body.owner).value;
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
    ok_unit(body, tail)
}

pub(crate) fn inspect<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    if let ExprKind::Match(input, _, MatchSource::ForLoopDesugar) = expr.kind
        && test(body)
        && only_loop(body, expr)
        && let Some(span) = cases(body, input)
    {
        body.record(span, "model-test-sequence", "An empty decoded list skips this test's only case loop. Try an empty suite and a wrong answer. Require cases at admission when the suite promises work, and keep empty expected outputs valid".into());
    }
}
