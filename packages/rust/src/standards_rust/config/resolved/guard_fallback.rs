use std::collections::HashMap;

use rustc_hir::{
    Arm, BindingMode, Expr, ExprKind, MatchSource, Pat, PatKind,
    def::{CtorOf, DefKind, Res},
};
use rustc_lexer::{FrontmatterAllowed, TokenKind, tokenize};
use rustc_middle::ty::{self, Ty};
use rustc_span::{BytePos, Span, def_id::DefId};
use serde::Serialize;

use crate::analysis::{Body, Site};
use crate::proof::{Declaration, SourceProof};

#[derive(Serialize)]
enum Payload {
    Scalar(String),
    Choice {
        declaration: Declaration,
        variants: Vec<Declaration>,
    },
}

#[derive(Serialize)]
struct Guard {
    index: usize,
    arm: Site,
    variant: Declaration,
    field: Declaration,
    payload: Payload,
}

#[derive(Serialize)]
struct Coverage {
    subject: Declaration,
    fallback: Site,
    guards: Vec<Guard>,
}

fn copied<'tcx>(body: &Body<'_, 'tcx>, ty: Ty<'tcx>) -> Option<Payload> {
    let tcx = body.analysis.tcx;
    if !tcx.type_is_copy_modulo_regions(
        ty::TypingEnv::non_body_analysis(tcx, body.owner),
        ty,
    ) {
        return None;
    }
    if matches!(
        ty.kind(),
        ty::Bool | ty::Char | ty::Int(_) | ty::Uint(_) | ty::Float(_)
    ) {
        return Some(Payload::Scalar(ty.to_string()));
    }
    let ty::Adt(adt, args) = *ty.kind() else {
        return None;
    };
    if !adt.is_enum() || !args.is_empty() {
        return None;
    }
    let mut variants = Vec::new();
    for variant in adt.variants() {
        if !variant.fields.is_empty() {
            return None;
        }
        variants.push(Declaration::of(body.analysis, variant.def_id)?);
    }
    Some(Payload::Choice {
        declaration: Declaration::of(body.analysis, adt.did())?,
        variants,
    })
}

fn variant(body: &Body<'_, '_>, pattern: &Pat<'_>) -> Option<DefId> {
    let resolution = if let PatKind::TupleStruct(ref path, ..)
    | PatKind::Struct(ref path, ..) = pattern.kind
    {
        body.checked.qpath_res(path, pattern.hir_id)
    } else {
        crate::enums::pattern_variant(body.checked, pattern)?
    };
    if let Res::Def(DefKind::Ctor(CtorOf::Variant, _), id) = resolution {
        body.analysis.tcx.opt_parent(id)
    } else if let Res::Def(DefKind::Variant, id) = resolution {
        Some(id)
    } else {
        None
    }
}

fn sole_field<'tcx>(pattern: &'tcx Pat<'tcx>) -> Option<&'tcx Pat<'tcx>> {
    let PatKind::TupleStruct(_, [field], rest) = pattern.kind else {
        return None;
    };
    if rest.as_opt_usize().is_some() || field.span.from_expansion() {
        return None;
    }
    Some(field)
}

fn guard<'tcx>(
    body: &Body<'_, 'tcx>,
    arm: &'tcx Arm<'tcx>,
    subject: Ty<'tcx>,
    index: usize,
) -> Option<(DefId, Guard)> {
    let field = sole_field(arm.pat)?;
    let PatKind::Binding(BindingMode::NONE, binding, _, None) = field.kind
    else {
        return None;
    };
    if body.checked.pat_binding_modes().get(binding) != Some(&BindingMode::NONE)
        || body.checked.pat_ty(arm.pat) != subject
    {
        return None;
    }
    let id = variant(body, arm.pat)?;
    let ty::Adt(adt, _) = *subject.kind() else {
        return None;
    };
    let [payload] = adt.variant_with_id(id).fields.raw.as_slice() else {
        return None;
    };
    Some((
        id,
        Guard {
            index,
            arm: body.analysis.site(arm.span)?,
            variant: Declaration::of(body.analysis, id)?,
            field: Declaration::of(body.analysis, payload.did)?,
            payload: copied(body, body.checked.pat_ty(field))?,
        },
    ))
}

const fn alternatives<'tcx>(pattern: &'tcx Pat<'tcx>) -> &'tcx [Pat<'tcx>] {
    if let PatKind::Or(options) = pattern.kind {
        options
    } else {
        std::slice::from_ref(pattern)
    }
}

fn written(body: &Body<'_, '_>, span: Span, next: Span) -> Option<Span> {
    if span.from_expansion() || span.hi() > next.lo() {
        return None;
    }
    let gap = span.shrink_to_hi().with_hi(next.lo());
    let text = body
        .analysis
        .tcx
        .sess
        .source_map()
        .span_to_snippet(gap)
        .ok()?;
    let mut end = span.hi();
    for token in tokenize(&text, FrontmatterAllowed::No) {
        end = end + BytePos(token.len);
        if token.kind == TokenKind::Comma {
            return Some(span.with_hi(end));
        }
        if !matches!(
            token.kind,
            TokenKind::Whitespace
                | TokenKind::LineComment { .. }
                | TokenKind::BlockComment { .. }
        ) {
            return None;
        }
    }
    Some(span)
}

fn intercepted(
    body: &Body<'_, '_>,
    patterns: &[Pat<'_>],
    pending: &mut HashMap<DefId, Guard>,
) -> Vec<Guard> {
    let mut guards = Vec::new();
    for pattern in patterns {
        let Some(id) = variant(body, pattern) else {
            pending.clear();
            break;
        };
        if let Some(saved) = pending.remove(&id)
            && let Some(field) = sole_field(pattern)
            && matches!(field.kind, PatKind::Wild)
        {
            guards.push(saved);
        }
    }
    guards
}

fn coverage<'tcx>(
    body: &Body<'_, 'tcx>,
    subject: Ty<'tcx>,
    arms: &'tcx [Arm<'tcx>],
    proofs: &mut [Option<SourceProof>],
) {
    let ty::Adt(adt, args) = *subject.kind() else {
        return;
    };
    if !adt.is_enum() || !adt.did().is_local() || !args.is_empty() {
        return;
    }
    let mut pending = HashMap::new();
    for (index, arm) in arms.iter().enumerate() {
        let options = alternatives(arm.pat);
        let guards = intercepted(body, options, &mut pending);
        if arm.guard.is_some()
            && let Some((id, guarded)) = guard(body, arm, subject, index)
        {
            let _ = pending.insert(id, guarded);
        }
        if arm.guard.is_some() || guards.len() != options.len() {
            continue;
        }
        let Some(declaration) = Declaration::of(body.analysis, adt.did())
        else {
            return;
        };
        let Some(fallback) = body.analysis.site(arm.span) else {
            continue;
        };
        let group = Coverage {
            subject: declaration,
            fallback,
            guards,
        };
        let proof = SourceProof::group(
            body.analysis.tcx,
            arm.span,
            &group,
            group.guards.len(),
        );
        for prior in group.guards {
            proofs[prior.index].clone_from(&proof);
        }
    }
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let ExprKind::Match(subject, arms, MatchSource::Normal) = expr.kind else {
        return;
    };
    if !arms.iter().any(|arm| arm.guard.is_some()) {
        return;
    }
    let mut proofs = vec![None; arms.len()];
    let source = body.analysis.tcx.sess.source_map();
    if !expr.span.from_expansion()
        && !body.analysis.has_macro(expr.span)
        && body.checked.expr_adjustments(subject).is_empty()
        && let Ok(snippet) = source.span_to_snippet(expr.span)
        && !tokenize(&snippet, FrontmatterAllowed::No)
            .any(|token| token.kind == TokenKind::Pound)
    {
        coverage(body, body.ty(subject), arms, &mut proofs);
    }
    for (index, proof) in proofs.into_iter().enumerate() {
        let arm = &arms[index];
        if arm.guard.is_some() {
            let extent = arms
                .get(index + 1)
                .and_then(|next| written(body, arm.span, next.span));
            body.analysis.prove(
                (body.owner, extent.unwrap_or(arm.span)),
                "guard-sibling",
                extent.and(proof),
            );
        }
    }
}
