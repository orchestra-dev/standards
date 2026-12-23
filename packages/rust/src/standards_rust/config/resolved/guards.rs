use std::ops::ControlFlow;

use rustc_hir::{
    BinOpKind, Block, Expr, ExprKind, HirId, LoopSource, MatchSource,
    Mutability, Pat, PatExprKind, PatKind, Stmt, StmtKind, UnOp,
    def::{DefKind, Res},
    def_id::DefId,
    intravisit::{self, Visitor},
};
use rustc_middle::ty;
use rustc_span::{
    Symbol,
    hygiene::{DesugaringKind, ExpnKind},
    sym,
};

use crate::analysis::Body;

pub(crate) const ORDERED: &str = "ordered-return-guard";

const fn statement<'hir>(stmt: &'hir Stmt<'hir>) -> Option<&'hir Expr<'hir>> {
    match stmt.kind {
        StmtKind::Expr(expr) | StmtKind::Semi(expr) => Some(expr),
        StmtKind::Let(_) | StmtKind::Item(_) => None,
    }
}

fn one_way<'hir>(
    expr: &'hir Expr<'hir>,
) -> Option<(&'hir Expr<'hir>, &'hir Expr<'hir>)> {
    let ExprKind::If(test, then, None) = expr.kind else {
        return None;
    };
    let ExprKind::Block(branch, None) = then.kind else {
        return None;
    };
    let exit = match (branch.stmts, branch.expr) {
        ([], Some(exit)) => exit,
        ([stmt], None) => statement(stmt)?,
        _ => return None,
    };
    if expr.span.from_expansion()
        || exit.span.from_expansion()
        || !matches!(exit.kind, ExprKind::Ret(_))
    {
        return None;
    }
    let condition = test.peel_drop_temps();
    if condition.span.from_expansion() {
        return None;
    }
    Some((condition, exit))
}

fn local(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<HirId> {
    let ExprKind::Path(ref path) = expr.kind else {
        return None;
    };
    let Res::Local(id) = body.checked.qpath_res(path, expr.hir_id) else {
        return None;
    };
    Some(id)
}

fn constructor(body: &Body<'_, '_>, result: Res) -> Option<DefId> {
    let Res::Def(DefKind::Ctor(..), id) = result else {
        return None;
    };
    Some(body.analysis.tcx.parent(id))
}

fn value_variant(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<DefId> {
    let path = if let ExprKind::Call(function, _) = expr.kind {
        function
    } else {
        expr
    };
    let ExprKind::Path(ref reference) = path.kind else {
        return None;
    };
    constructor(body, body.checked.qpath_res(reference, path.hir_id))
}

fn pattern_variant(body: &Body<'_, '_>, pattern: &Pat<'_>) -> Option<DefId> {
    if let PatKind::TupleStruct(ref path, _, _) = pattern.kind {
        return constructor(body, body.checked.qpath_res(path, pattern.hir_id));
    }
    let PatKind::Expr(value) = pattern.kind else {
        return None;
    };
    let PatExprKind::Path(ref path) = value.kind else {
        return None;
    };
    let hir_id = value.hir_id;
    constructor(body, body.checked.qpath_res(path, hir_id))
}

fn identity<'hir>(
    body: &Body<'_, 'hir>,
    mut condition: &'hir Expr<'hir>,
    exit: &'hir Expr<'hir>,
) -> bool {
    let ExprKind::Ret(Some(value)) = exit.kind else {
        return false;
    };
    let negated = if let ExprKind::Unary(UnOp::Not, inner) = condition.kind {
        condition = inner;
        true
    } else {
        false
    };
    if condition.span.from_expansion() {
        return true;
    }
    let tcx = body.analysis.tcx;
    let result = value_variant(body, value);
    let none = matches!(result, Some(id) if
        tcx.is_diagnostic_item(sym::Option, tcx.parent(id))
            && tcx.item_name(id) == sym::None);
    if let Some(call) = body.call(condition) {
        let receiver = call
            .first()
            .and_then(|recv| local(body, recv.peel_borrows()));
        let same = receiver.is_some() && local(body, value) == receiver;
        let option_test =
            Symbol::intern(if negated { "is_some" } else { "is_none" });
        let result_test =
            Symbol::intern(if negated { "is_ok" } else { "is_err" });
        if (none || same) && call.inherent(tcx, sym::Option, option_test)
            || same && call.inherent(tcx, sym::Result, result_test)
        {
            return true;
        }
    }
    if none
        && let ExprKind::Binary(operator, left, right) = condition.kind
        && operator.node
            == if negated {
                BinOpKind::Ne
            } else {
                BinOpKind::Eq
            }
        && [left, right]
            .iter()
            .any(|operand| value_variant(body, operand) == result)
    {
        return true;
    }
    let Some(variant) = result else {
        return false;
    };
    let family = tcx.parent(variant);
    let name = tcx.item_name(variant);
    let ExprKind::Let(check) = condition.kind else {
        return false;
    };
    let Some(from) = pattern_variant(body, check.pat) else {
        return false;
    };
    if from != variant {
        return false;
    }
    if tcx.is_diagnostic_item(sym::Option, family) && name == sym::None {
        return true;
    }
    (tcx.is_diagnostic_item(sym::Result, family) && name == sym::Err)
        || (tcx.is_diagnostic_item(sym::ControlFlow, family)
            && name == sym::Break)
}

struct Reference<'a, 'tcx> {
    body: &'a Body<'a, 'tcx>,
    binding: HirId,
}

impl<'tcx> Visitor<'tcx> for Reference<'_, 'tcx> {
    type Result = ControlFlow<()>;

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) -> Self::Result {
        if local(self.body, expr) == Some(self.binding) {
            return ControlFlow::Break(());
        }
        intravisit::walk_expr(self, expr)
    }
}

fn references<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    binding: HirId,
) -> bool {
    Reference { body, binding }.visit_expr(expr).is_break()
}

fn read_binding<'tcx>(
    body: &Body<'_, 'tcx>,
    stmt: &'tcx Stmt<'tcx>,
) -> Option<HirId> {
    let StmtKind::Let(declaration) = stmt.kind else {
        return None;
    };
    let PatKind::Binding(_, id, _, None) = declaration.pat.kind else {
        return None;
    };
    let value = declaration.init?;
    let ExprKind::Match(tried, _, MatchSource::TryDesugar(_)) = value.kind
    else {
        return None;
    };
    let ExprKind::Call(_, [source]) = tried.kind else {
        return None;
    };
    let _ = body.call(source)?;
    Some(id)
}

fn operation<'tcx>(body: &Body<'_, 'tcx>, candidate: &'tcx Expr<'tcx>) -> bool {
    let inner = candidate.peel_drop_temps();
    let expr = if let ExprKind::Break(_, Some(value)) = inner.kind {
        value
    } else {
        inner
    };
    if matches!(expr.kind, ExprKind::Match(_, _, MatchSource::TryDesugar(_))) {
        return true;
    }
    let Some(call) = body.call(expr) else {
        return false;
    };
    matches!(
        body.analysis.tcx.def_kind(call.def),
        DefKind::Fn | DefKind::AssocFn
    )
}

fn uses_later<'tcx>(
    body: &Body<'_, 'tcx>,
    rest: &'tcx [Stmt<'tcx>],
    tail: Option<&'tcx Expr<'tcx>>,
    binding: HirId,
) -> bool {
    rest.iter()
        .filter_map(|stmt| match stmt.kind {
            StmtKind::Let(declaration) => declaration.init,
            StmtKind::Item(_) | StmtKind::Semi(_) | StmtKind::Expr(_) => {
                statement(stmt)
            }
        })
        .chain(tail)
        .any(|expr| operation(body, expr) && references(body, expr, binding))
}

fn writes_borrowed(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    let (ExprKind::Assign(target, _, _) | ExprKind::AssignOp(_, target, _)) =
        expr.kind
    else {
        return false;
    };
    let mut place = target;
    while let ExprKind::Field(base, _) | ExprKind::Unary(UnOp::Deref, base) =
        place.kind
    {
        place = base;
    }
    target.hir_id != place.hir_id
        && local(body, place).is_some()
        && matches!(
            body.checked.expr_ty(place).kind(),
            ty::Ref(_, _, Mutability::Mut)
        )
}

fn continuation<'tcx>(
    body: &Body<'_, 'tcx>,
    rest: &'tcx [Stmt<'tcx>],
    tail: Option<&'tcx Expr<'tcx>>,
) -> bool {
    rest.iter().enumerate().any(|(index, stmt)| {
        let subsequent = &rest[index + 1..];
        if let Some(binding) = read_binding(body, stmt) {
            return uses_later(body, subsequent, tail, binding);
        }
        matches!(statement(stmt), Some(expr) if writes_borrowed(body, expr))
            && subsequent
                .iter()
                .filter_map(statement)
                .chain(tail)
                .any(|expr| operation(body, expr))
    })
}

fn local_block<'tcx>(body: &mut Body<'_, 'tcx>, block: &'tcx Block<'tcx>) {
    for (index, stmt) in block.stmts.iter().enumerate() {
        let Some(guard) = statement(stmt) else {
            continue;
        };
        let Some((condition, exit)) = one_way(guard) else {
            continue;
        };
        if !identity(body, condition, exit)
            && continuation(body, &block.stmts[index + 1..], block.expr)
        {
            body.record(exit.span, ORDERED, String::new());
        }
    }
}

fn loop_body<'hir>(
    block: &'hir Block<'hir>,
    source: LoopSource,
) -> Option<&'hir Block<'hir>> {
    match source {
        LoopSource::Loop => Some(block),
        LoopSource::While => {
            let ExprKind::If(_, branch, Some(_)) = block.expr?.kind else {
                return None;
            };
            let ExprKind::Block(body, None) = branch.kind else {
                return None;
            };
            Some(body)
        }
        LoopSource::ForLoop => {
            let [stmt] = block.stmts else {
                return None;
            };
            let ExprKind::Match(_, [_, selected], MatchSource::ForLoopDesugar) =
                statement(stmt)?.kind
            else {
                return None;
            };
            let ExprKind::Block(body, None) = selected.body.kind else {
                return None;
            };
            Some(body)
        }
    }
}

pub(crate) fn inspect<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    if expr.span.is_dummy() {
        return;
    }
    if expr.span.from_expansion() {
        let expansion = expr.span.ctxt().outer_expn_data();
        if !matches!(
            expansion.kind,
            ExpnKind::Desugaring(DesugaringKind::ForLoop)
        ) || expansion.call_site.from_expansion()
        {
            return;
        }
    }
    if let ExprKind::Block(block, None) = expr.kind
        && expr.hir_id
            == body.analysis.tcx.hir_body_owned_by(body.owner).value.hir_id
    {
        local_block(body, block);
    }
    if let ExprKind::Loop(block, _, source, _) = expr.kind
        && let Some(contents) = loop_body(block, source)
    {
        local_block(body, contents);
    }
}
