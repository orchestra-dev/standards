use std::collections::{HashMap, HashSet};

use rustc_hir::{Arm, Expr, ExprKind, MatchSource, Pat, PatKind, def::Res};
use rustc_middle::ty::{self, AdtDef};
use rustc_span::Symbol;

use crate::analysis::Body;
use crate::enums::{grouped, pattern_variant, unit_enum, variant};

#[derive(Default, PartialEq)]
enum Progression {
    #[default]
    Fixed,
    Conditional,
}

#[derive(Default)]
struct Steps {
    edges: HashMap<Symbol, Symbol>,
    progression: Progression,
}

impl Steps {
    fn chain(&self, count: usize) -> bool {
        if self.progression == Progression::Conditional
            || self.edges.len() + 1 != count
        {
            return false;
        }
        let targets: HashSet<_> = self.edges.values().collect();
        let Some(start) = self.edges.keys().find(|key| !targets.contains(key))
        else {
            return false;
        };
        std::iter::successors(Some(start), |key| self.edges.get(key))
            .take(count + 1)
            .count()
            == count
    }
}

fn path(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<Res> {
    let ExprKind::Path(ref reference) = expr.kind else {
        return None;
    };
    Some(body.checked.qpath_res(reference, expr.hir_id))
}

fn nested<'tcx>(
    body: &Body<'_, 'tcx>,
    outer: AdtDef<'tcx>,
    pat: &'tcx Pat<'tcx>,
) -> Option<(Symbol, AdtDef<'tcx>, Symbol)> {
    let PatKind::TupleStruct(ref reference, [step], _) = pat.kind else {
        return None;
    };
    let tcx = body.analysis.tcx;
    let mode =
        variant(tcx, outer, body.checked.qpath_res(reference, pat.hir_id))?;
    let inner = unit_enum(body.checked.pat_ty(step))?;
    let from = variant(tcx, inner, pattern_variant(body.checked, step)?)?;
    Some((mode, inner, from))
}

fn transitions<'tcx>(
    body: &Body<'_, 'tcx>,
    outer: AdtDef<'tcx>,
    arms: &'tcx [Arm<'tcx>],
) -> Option<String> {
    let tcx = body.analysis.tcx;
    let mut groups = HashMap::<_, Steps>::new();
    for arm in arms {
        let Some((mode, inner, from)) = nested(body, outer, arm.pat) else {
            continue;
        };
        if inner.variants().len() < 3 {
            continue;
        }
        let steps = groups.entry((inner, mode)).or_default();
        if arm.guard.is_some() {
            steps.progression = Progression::Conditional;
            continue;
        }
        if let ExprKind::Call(constructor, [step]) = grouped(arm.body).kind
            && let Some(target) =
                path(body, constructor).and_then(|p| variant(tcx, outer, p))
            && target == mode
            && let Some(to) =
                path(body, step).and_then(|p| variant(tcx, inner, p))
            && steps.edges.insert(from, to).is_some()
        {
            steps.progression = Progression::Conditional;
        }
    }
    groups
        .iter()
        .filter_map(|((inner, mode), steps)| {
            if steps.chain(inner.variants().len())
                && groups.iter().any(|((other, key), candidate)| {
                    other == inner
                        && key != mode
                        && candidate.progression == Progression::Fixed
                        && candidate.edges == steps.edges
                })
            {
                Some(tcx.item_name(inner.did()).to_string())
            } else {
                None
            }
        })
        .min()
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if !expr.span.from_expansion()
        && let ExprKind::Match(subject, arms, MatchSource::Normal) = expr.kind
        && arms.len() >= 4
        && let ty::Adt(outer, _) = *body.ty(subject).peel_refs().kind()
        && outer.is_enum()
        && body.ty(subject).peel_refs() == body.ty(expr)
        && let Some(name) = transitions(body, outer, arms)
    {
        body.record(expr.span, "model-shared-progression", format!("Several states advance through the same {name} sequence. Review moving the next step to {name} and keeping each completion in its enclosing state"));
    }
}
