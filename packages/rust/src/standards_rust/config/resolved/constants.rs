use std::collections::HashSet;

use rustc_hir::{
    Arm, ConstContext, Expr, ExprKind, MatchSource, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty;
use rustc_span::{Span, def_id::LocalDefId, sym};

use crate::analysis::{Analysis, Body};
use crate::enums::{grouped, pattern_variant};

#[derive(Default)]
pub(crate) struct Construction {
    helpers: HashSet<LocalDefId>,
    fallbacks: Vec<(LocalDefId, Span)>,
}

fn returns_input<'tcx>(body: &Body<'_, 'tcx>, arm: &Arm<'tcx>) -> bool {
    let PatKind::TupleStruct(ref path, [inner], _) = arm.pat.kind else {
        return false;
    };
    let Res::Def(DefKind::Ctor(..), id) =
        body.checked.qpath_res(path, arm.pat.hir_id)
    else {
        return false;
    };
    let tcx = body.analysis.tcx;
    let items = tcx.lang_items();
    let variant = tcx.opt_parent(id);
    (variant == items.option_some_variant()
        || variant == items.result_ok_variant())
        && matches!(inner.kind, PatKind::Binding(_, binding, _, None)
            if body.immutable_local(grouped(arm.body)) == Some(binding))
}

fn substitutes(body: &Body<'_, '_>, arm: &Arm<'_>) -> bool {
    let tcx = body.analysis.tcx;
    let failed = if let PatKind::TupleStruct(ref path, [error], _) =
        arm.pat.kind
    {
        matches!(error.kind, PatKind::Wild)
            && matches!(body.checked.qpath_res(path, arm.pat.hir_id),
                Res::Def(DefKind::Ctor(..), id) if tcx.opt_parent(id) == tcx.lang_items().result_err_variant())
    } else {
        matches!(pattern_variant(body.checked, arm.pat),
            Some(Res::Def(DefKind::Ctor(..), id)) if tcx.opt_parent(id) == tcx.lang_items().option_none_variant())
    };
    let value = grouped(arm.body);
    failed
        && matches!(value.kind, ExprKind::Path(ref path)
        if matches!(body.checked.qpath_res(path, value.hir_id),
            Res::Def(DefKind::Const | DefKind::AssocConst, _)))
}

fn fallback<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> Option<()> {
    let ExprKind::Match(input, [a, b], MatchSource::Normal) = expr.kind else {
        return None;
    };
    if a.guard.is_some() || b.guard.is_some() {
        return None;
    }
    let tcx = body.analysis.tcx;
    let call = body.call(body.initialized(input))?;
    let (None, [number]) = (call.receiver, call.args) else {
        return None;
    };
    let ty::Adt(output, _) = body.ty(expr).kind() else {
        return None;
    };
    let implementation = tcx.impl_of_assoc(call.def)?;
    let owner = tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip();
    if tcx.item_name(call.def) == sym::new
        && tcx.impl_opt_trait_ref(implementation).is_none()
        && matches!(owner.kind(), ty::Adt(adt, _) if adt == output)
        && body.ty(number).is_integral()
        && ((returns_input(body, a) && substitutes(body, b))
            || (returns_input(body, b) && substitutes(body, a)))
    {
        Some(())
    } else {
        None
    }
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if expr.span.from_expansion()
        || !matches!(
            expr.kind,
            ExprKind::Call(..) | ExprKind::MethodCall(..) | ExprKind::Match(..)
        )
    {
        return;
    }
    let Some(context) = body.analysis.tcx.hir_body_const_context(body.owner)
    else {
        return;
    };
    if !matches!(context, ConstContext::ConstFn) {
        if let Some(call) = body.call(expr)
            && let Some(local) = call.def.as_local()
        {
            let _ = body.analysis.construction.helpers.insert(local);
        }
        if fallback(body, expr).is_some() {
            report(body.analysis, (body.owner, expr.span));
        }
    } else if fallback(body, expr).is_some() {
        body.analysis
            .construction
            .fallbacks
            .push((body.owner, expr.span));
    }
}

fn report(analysis: &mut Analysis<'_>, site: (LocalDefId, Span)) {
    analysis.record(site, "constant-fallback", "A failed numeric constructor silently substitutes a constant. Reject invalid authored values during constant evaluation and pass the checked value to the helper".into());
}

pub(crate) fn finish(analysis: &mut Analysis<'_>) {
    let construction = std::mem::take(&mut analysis.construction);
    for site in construction.fallbacks {
        if construction.helpers.contains(&site.0) {
            report(analysis, site);
        }
    }
}
