use std::collections::{HashMap, HashSet};

use rustc_hir::{
    Expr, ExprKind, HirId, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, TyCtxt, TypeckResults};
use rustc_span::{Symbol, def_id::LocalDefId};

use crate::analysis::{Analysis, Body, Call};
use crate::enums::{grouped, variant};

pub(crate) type Constructors = HashMap<LocalDefId, Transition>;

pub(crate) struct Transition {
    destination: usize,
    effect: usize,
    pairs: HashSet<(Symbol, Symbol)>,
}

fn parameter(checked: &TypeckResults<'_>, expr: &Expr<'_>) -> Option<HirId> {
    let ExprKind::Path(ref path) = expr.kind else {
        return None;
    };
    let Res::Local(id) = checked.qpath_res(path, expr.hir_id) else {
        return None;
    };
    Some(id)
}

fn constructor(tcx: TyCtxt<'_>, owner: LocalDefId) -> Option<Transition> {
    if !matches!(tcx.def_kind(owner), DefKind::Fn | DefKind::AssocFn)
        || tcx.def_span(owner).from_expansion()
        || !tcx.has_typeck_results(owner)
    {
        return None;
    }
    let body = tcx.hir_body_owned_by(owner);
    let result = grouped(body.value);
    let ExprKind::Struct(_, fields, _) = result.kind else {
        return None;
    };
    let checked = tcx.typeck_body(body.id());
    if !matches!(checked.expr_ty(result).kind(), ty::Adt(adt, _) if adt.is_struct())
    {
        return None;
    }
    let slot = |value| {
        let id = parameter(checked, value)?;
        body.params.iter().position(|arg| {
            matches!(arg.pat.kind,
            PatKind::Binding(_, key, _, None) if key == id)
        })
    };
    let mut destination = None;
    let mut effect = None;
    for field in fields {
        let expr = grouped(field.expr);
        let (target, value) = if let ExprKind::Call(_, [value]) = expr.kind
            && let Some(call) = Call::resolved(checked, expr)
            && matches!(tcx.def_kind(call.def), DefKind::Ctor(..))
            && tcx.opt_parent(call.def)
                == tcx.lang_items().option_some_variant()
        {
            (&mut effect, value)
        } else {
            (&mut destination, expr)
        };
        if matches!(checked.expr_ty(value).kind(), ty::Adt(adt, _) if adt.is_enum())
            && let Some(index) = slot(value)
            && target.replace(index).is_some()
        {
            return None;
        }
    }
    Some(Transition {
        destination: destination?,
        effect: effect?,
        pairs: HashSet::new(),
    })
}

pub(crate) fn constructors(tcx: TyCtxt<'_>) -> Constructors {
    tcx.hir_body_owners()
        .filter_map(|id| Some((id, constructor(tcx, id)?)))
        .collect()
}

fn choice<'tcx>(
    body: &Body<'_, 'tcx>,
    input: &'tcx Expr<'tcx>,
) -> Option<Symbol> {
    let arg = body.initialized(input);
    let ExprKind::Path(ref path) = arg.kind else {
        return None;
    };
    let ty::Adt(adt, _) = *body.ty(arg).kind() else {
        return None;
    };
    variant(
        body.analysis.tcx,
        adt,
        body.checked.qpath_res(path, arg.hir_id),
    )
}

pub(crate) fn observe<'tcx>(body: &mut Body<'_, 'tcx>, call: &Call<'tcx>) {
    let Some(id) = call.def.as_local() else {
        return;
    };
    let Some(item) = body.analysis.transitions.get(&id) else {
        return;
    };
    let argument =
        |index| call.receiver.into_iter().chain(call.args.iter()).nth(index);
    let pair = argument(item.destination)
        .zip(argument(item.effect))
        .and_then(|(phase, effect)| {
            if body.ty(phase) == body.ty(effect) {
                return None;
            }
            Some((choice(body, phase)?, choice(body, effect)?))
        });
    if let Some(observed) = pair
        && let Some(transition) = body.analysis.transitions.get_mut(&id)
    {
        let _ = transition.pairs.insert(observed);
    } else {
        let _ = body.analysis.transitions.remove(&id);
    }
}

pub(crate) fn finish(analysis: &mut Analysis<'_>) {
    for (id, item) in std::mem::take(&mut analysis.transitions) {
        let mut phases = HashSet::new();
        let mut effects = HashSet::new();
        if item.pairs.len() >= 2
            && item.pairs.iter().all(|(phase, effect)| {
                phases.insert(phase) && effects.insert(effect)
            })
        {
            analysis.record((id, analysis.tcx.def_span(id)), "model-transition", "Callers pair each destination with one effect. Review naming each transition and constructing its destination and effect together. Keep independently variable effects separate".into());
        }
    }
}
