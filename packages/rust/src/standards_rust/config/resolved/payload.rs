use rustc_hir::{
    Expr, ExprKind, HirId, MatchSource, Node, Pat, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty;
use rustc_span::{Symbol, def_id::DefId};

use crate::analysis::Body;

fn place<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<(HirId, Option<Symbol>)> {
    let (base, field) = if let ExprKind::Field(base, field) = value.kind {
        let ty::Adt(adt, _) = body.ty(base).peel_refs().kind() else {
            return None;
        };
        if !adt.is_struct()
            || !adt.did().is_local()
            || !adt
                .non_enum_variant()
                .fields
                .iter()
                .any(|f| f.name == field.name)
        {
            return None;
        }
        (base, Some(field.name))
    } else {
        (value, None)
    };
    let id = body.immutable_local(base)?;
    if body.ty(base).is_mutable_ptr() {
        return None;
    }
    Some((id, field))
}

fn variant(body: &Body<'_, '_>, pattern: &Pat<'_>) -> Option<DefId> {
    let PatKind::Struct(ref path, _, _) = pattern.kind else {
        return None;
    };
    let Res::Def(DefKind::Variant, id) =
        body.checked.qpath_res(path, pattern.hir_id)
    else {
        return None;
    };
    Some(id)
}

fn shared<'tcx>(
    body: &Body<'_, 'tcx>,
    subject: &'tcx Expr<'tcx>,
    pattern: &'tcx Pat<'tcx>,
    tested: DefId,
) -> Option<()> {
    let PatKind::Or([left, right]) = pattern.kind else {
        return None;
    };
    let ty::Adt(adt, args) = *body.ty(subject).peel_refs().kind() else {
        return None;
    };
    if !adt.did().is_local() || !adt.is_enum() {
        return None;
    }
    let fields = |pat: &'tcx Pat<'tcx>| {
        let PatKind::Struct(_, parts, None) = pat.kind else {
            return None;
        };
        if parts.is_empty()
            || !parts.iter().all(|part| {
                part.is_shorthand
                    && matches!(part.pat.kind, PatKind::Binding(_, _, _, None))
            })
        {
            return None;
        }
        let id = variant(body, pat)?;
        adt.variants().iter().find(|v| v.def_id == id)
    };
    let first = fields(left)?;
    let second = fields(right)?;
    if first.def_id == second.def_id
        || ![first.def_id, second.def_id].contains(&tested)
    {
        return None;
    }
    let signature = |field: &ty::FieldDef| {
        (
            field.name,
            field.ty(body.analysis.tcx, args).skip_norm_wip(),
        )
    };
    if first
        .fields
        .iter()
        .map(signature)
        .eq(second.fields.iter().map(signature))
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
    let ExprKind::Match(input, [case, _], MatchSource::Normal) = expr.kind
    else {
        return;
    };
    let tcx = body.analysis.tcx;
    let expansion = expr.span.ctxt().outer_expn_data();
    if !matches!(expansion.macro_def_id, Some(id) if tcx.is_diagnostic_item(Symbol::intern("matches_macro"), id))
        || expansion.call_site.from_expansion()
        || case.guard.is_some()
        || !matches!(case.pat.kind, PatKind::Struct(_, [], Some(_)))
    {
        return;
    }
    let Some(tested) = variant(body, case.pat) else {
        return;
    };
    let Some(target) = place(body, input) else {
        return;
    };
    for (parent_id, node) in tcx.hir_parent_iter(expr.hir_id) {
        if parent_id.owner != expr.hir_id.owner
            || matches!(
                node,
                Node::Expr(Expr {
                    kind: ExprKind::Closure(_),
                    ..
                })
            )
        {
            break;
        }
        if let Node::Arm(arm) = node
            && arm.guard.is_none()
            && let Node::Expr(parent) = tcx.parent_hir_node(arm.hir_id)
            && let ExprKind::Match(subject, _, MatchSource::Normal) =
                parent.kind
            && !parent.span.from_expansion()
            && place(body, subject) == Some(target)
            && shared(body, subject, arm.pat, tested).is_some()
        {
            body.record(arm.pat.span, "model-shared-payload", "This arm binds the same fields and tests the variant again. Use a named mode for shared steps or separate arms for distinct operations".into());
            break;
        }
    }
}
