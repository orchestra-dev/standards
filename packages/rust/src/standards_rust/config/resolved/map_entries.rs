use std::collections::HashSet;

use rustc_hir::{
    Expr, ExprKind, Node,
    def::{CtorKind, DefKind, Res},
};
use rustc_lexer::{FrontmatterAllowed, TokenKind, tokenize};
use rustc_middle::ty::{self, Ty, print::with_no_trimmed_paths};
use rustc_span::{Symbol, def_id::DefId, sym};

use crate::analysis::{Body, Site, iterator};
use crate::ordered::{collection, variant_key};
use crate::proof::{Declaration, SourceProof};

fn direct(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    !expr.span.from_expansion()
        && body.checked.expr_adjustments(expr).is_empty()
}

fn variant<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    expected: Ty<'tcx>,
) -> Option<DefId> {
    let ExprKind::Path(ref path) = expr.kind else {
        return None;
    };
    let Res::Def(DefKind::Ctor(_, CtorKind::Const), ctor) =
        body.checked.qpath_res(path, expr.hir_id)
    else {
        return None;
    };
    if !direct(body, expr) || body.ty(expr) != expected {
        return None;
    }
    Some(body.analysis.tcx.parent(ctor))
}

fn constructor<'tcx>(
    body: &Body<'_, 'tcx>,
    array: &'tcx Expr<'tcx>,
) -> Option<ty::GenericArgs<'tcx>> {
    let tcx = body.analysis.tcx;
    let Node::Expr(expr) = tcx.parent_hir_node(array.hir_id) else {
        return None;
    };
    let ExprKind::Call(callee, [_]) = expr.kind else {
        return None;
    };
    let ty::FnDef(id, method_args) = *body.ty(callee).kind() else {
        return None;
    };
    let ExprKind::Path(ref path) = callee.kind else {
        return None;
    };
    if body.checked.qpath_res(path, callee.hir_id)
        != Res::Def(DefKind::AssocFn, id)
        || !tcx.is_diagnostic_item(sym::From, tcx.trait_of_assoc(id)?)
        || !direct(body, array)
        || !direct(body, expr)
        || !direct(body, callee)
        || body.analysis.has_macro(expr.span)
    {
        return None;
    }
    let map = collection(tcx, body.ty(expr), sym::BTreeMap)?;
    let key = map.type_at(0);
    let value = map.type_at(1);
    if !matches!(key.kind(), ty::Adt(_, args) if args.is_empty())
        || !matches!(value.kind(), ty::Adt(_, args) if args.is_empty())
    {
        return None;
    }
    let source = tcx.sess.source_map().span_to_snippet(array.span).ok()?;
    if tokenize(&source, FrontmatterAllowed::No)
        .any(|token| token.kind == TokenKind::Pound)
    {
        return None;
    }
    let selected = ty::Instance::try_resolve(
        tcx,
        ty::TypingEnv::non_body_analysis(tcx, body.owner),
        id,
        method_args.skip_binder(),
    )
    .ok()??;
    let method = selected.def_id();
    let implementation = tcx.impl_of_assoc(method)?;
    let conversion = tcx
        .impl_opt_trait_ref(implementation)?
        .instantiate(tcx, selected.args)
        .skip_norm_wip();
    if method.krate != tcx.get_diagnostic_item(sym::BTreeMap)?.krate
        || conversion.def_id != tcx.trait_of_assoc(id)?
        || conversion.self_ty() != body.ty(expr)
        || conversion.args.type_at(1) != body.ty(array)
    {
        return None;
    }
    Some(map)
}

fn contains_tuple(value: Ty<'_>) -> bool {
    value.walk().filter_map(ty::GenericArg::as_type).any(
        |part| matches!(part.kind(), ty::Tuple(items) if !items.is_empty()),
    )
}

fn named_value<'tcx>(tcx: ty::TyCtxt<'tcx>, ty: Ty<'tcx>) -> Option<DefId> {
    let ty::Adt(adt, args) = *ty.kind() else {
        return None;
    };
    if !args.is_empty() || adt.is_union() {
        return None;
    }
    for variant in adt.variants() {
        if variant.ctor.is_some() && variant.fields.len() > 1 {
            return None;
        }
        if variant
            .fields
            .iter()
            .any(|field| contains_tuple(field.ty(tcx, args).skip_norm_wip()))
        {
            return None;
        }
    }
    Some(adt.did())
}

#[derive(serde::Serialize)]
struct Catalogue {
    array: Site,
    key: Declaration,
    value: Declaration,
    variants: Vec<Declaration>,
}

fn literal<'tcx>(
    body: &Body<'_, 'tcx>,
    array: &'tcx Expr<'tcx>,
    rows: &'tcx [Expr<'tcx>],
) -> Option<SourceProof> {
    let tcx = body.analysis.tcx;
    let map = constructor(body, array)?;
    let key_ty = map.type_at(0);
    let value_ty = map.type_at(1);
    let key = variant_key(tcx, key_ty)?;
    let value = named_value(tcx, value_ty)?;
    let mut keys = HashSet::new();
    let mut variants = Vec::new();
    for row in rows {
        let ExprKind::Tup([name, payload]) = row.kind else {
            return None;
        };
        let member = variant(body, name, key_ty)?;
        if !keys.insert(member)
            || !direct(body, row)
            || !direct(body, payload)
            || body.ty(payload) != value_ty
        {
            return None;
        }
        variants.push(Declaration::of(body.analysis, member)?);
    }
    let catalogue = Catalogue {
        array: body.analysis.site(array.span)?,
        key: Declaration::of(body.analysis, key)?,
        value: Declaration::of(body.analysis, value)?,
        variants,
    };
    SourceProof::group(tcx, array.span, &catalogue, rows.len())
}

#[derive(serde::Serialize)]
struct Projection {
    pair: Site,
    destination: String,
    declarations: Vec<Declaration>,
}

fn projection<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    pair: &'tcx Expr<'tcx>,
) -> Option<SourceProof> {
    let tcx = body.analysis.tcx;
    let Node::Expr(map) = tcx.parent_hir_node(expr.hir_id) else {
        return None;
    };
    let Node::Expr(collect) = tcx.parent_hir_node(map.hir_id) else {
        return None;
    };
    let call = body.call(collect)?;
    if iterator(body, &call)? != Symbol::intern("collect")
        || call.receiver?.hir_id != map.hir_id
        || iterator(body, &body.call(map)?)? != sym::map
        || pair.span.from_expansion()
        || body.analysis.has_macro(expr.span)
        || [collect, map, expr].iter().any(|part| !direct(body, part))
    {
        return None;
    }
    let _ = collection(tcx, body.ty(collect), sym::BTreeMap)
        .or_else(|| collection(tcx, body.ty(collect), sym::HashMap))?;
    let ty = body.ty(collect);
    let mut declarations = Vec::new();
    for arg in ty.walk().filter_map(ty::GenericArg::as_type) {
        if let ty::Adt(adt, _) = arg.kind()
            && adt.did().is_local()
        {
            declarations.push(Declaration::of(body.analysis, adt.did())?);
        }
    }
    let target = Projection {
        pair: body.analysis.site(pair.span)?,
        destination: with_no_trimmed_paths!(ty.to_string()),
        declarations,
    };
    SourceProof::new(tcx, pair.span, &target)
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if let ExprKind::Array(rows) = expr.kind
        && rows
            .iter()
            .any(|row| matches!(row.kind, ExprKind::Tup([_, _])))
    {
        let proof = literal(body, expr, rows);
        for row in rows
            .iter()
            .filter(|row| matches!(row.kind, ExprKind::Tup([_, _])))
        {
            body.analysis.prove(
                (body.owner, row.span),
                "map-pair",
                proof.clone(),
            );
        }
    }
    if let ExprKind::Closure(closure) = expr.kind {
        let pair = tcx.hir_body(closure.body).value;
        if matches!(pair.kind, ExprKind::Tup([_, _])) {
            let proof = projection(body, expr, pair);
            body.analysis
                .prove((body.owner, pair.span), "map-pair", proof);
        }
    }
}
