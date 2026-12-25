use std::collections::HashSet;

use rustc_ast::LitKind;
use rustc_hir::{Arm, Expr, ExprKind, MatchSource, Pat, PatExprKind, PatKind};

use crate::analysis::Body;
use crate::enums::{unit_enum, variant};

fn membership<'tcx>(
    body: &Body<'_, 'tcx>,
    inputs: &'tcx [Expr<'tcx>],
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let mut seen = HashSet::new();
    let mut source = None;
    for input in inputs {
        let call = body.call(input)?;
        let (Some(receiver), [arg]) = (call.receiver, call.args) else {
            return None;
        };
        let key = arg.peel_borrows();
        let ExprKind::Path(ref path) = key.kind else {
            return None;
        };
        let adt = unit_enum(body.ty(key))?;
        let name = variant(tcx, adt, body.checked.qpath_res(path, key.hir_id))?;
        let origin = (body.immutable_local(receiver)?, call.def, adt);
        if !body.ty(input).is_bool()
            || tcx.item_name(call.def).as_str() != "contains"
            || *source.get_or_insert(origin) != origin
            || !seen.insert(name)
        {
            return None;
        }
    }
    Some(())
}

fn literal(pat: &Pat<'_>, expected: LitKind) -> bool {
    matches!(pat.kind, PatKind::Expr(expr)
        if matches!(expr.kind, PatExprKind::Lit { lit, negated: false }
            if lit.node == expected))
}

fn first_hit(arm: &Arm<'_>, row: usize, width: usize) -> bool {
    if arm.guard.is_some() {
        return false;
    }
    let PatKind::Tuple(columns, rest) = arm.pat.kind else {
        return row == width && matches!(arm.pat.kind, PatKind::Wild);
    };
    rest.as_opt_usize().is_none()
        && columns.len() == width
        && columns.iter().enumerate().all(|(index, pat)| {
            if index == row {
                literal(pat, LitKind::Bool(true))
            } else {
                matches!(pat.kind, PatKind::Wild)
                    || (index < row && literal(pat, LitKind::Bool(false)))
            }
        })
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if !expr.span.from_expansion()
        && let ExprKind::Match(subject, arms, MatchSource::Normal) = expr.kind
        && let ExprKind::Tup(inputs) = subject.kind
        && inputs.len() >= 3
        && arms.len() == inputs.len() + 1
        && arms
            .iter()
            .enumerate()
            .all(|(row, arm)| first_hit(arm, row, inputs.len()))
        && membership(body, inputs).is_some()
    {
        body.record(expr.span, "model-ordered-priority", "The first matching key wins. Review an ordered list of keys and actions. Keep separate steps when several actions can run or checking a key has effects".into());
    }
}
