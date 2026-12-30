use std::collections::HashSet;

use rustc_hir::{
    Expr, ExprKind, Node,
    def::{CtorKind, DefKind, Res},
};
use rustc_lexer::{FrontmatterAllowed, TokenKind, tokenize};
use rustc_middle::ty::{self, Ty, print::with_no_trimmed_paths};
use rustc_span::{def_id::DefId, sym};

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
    if !direct(body, array)
        || !direct(body, expr)
        || body.analysis.has_macro(expr.span)
    {
        return None;
    }
    let destination = body.ty(expr);
    let map = collection(tcx, destination, sym::BTreeMap)
        .or_else(|| collection(tcx, destination, sym::HashMap))?;
    let source = tcx.sess.source_map().span_to_snippet(array.span).ok()?;
    if tokenize(&source, FrontmatterAllowed::No)
        .any(|token| token.kind == TokenKind::Pound)
    {
        return None;
    }
    if let ExprKind::MethodCall(_, receiver, [], _) = expr.kind
        && receiver.hir_id == array.hir_id
        && tcx.is_diagnostic_item(
            sym::Into,
            tcx.trait_of_assoc(body.call(expr)?.def)?,
        )
    {
        return Some(map);
    }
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
        || !direct(body, callee)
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
    let ty::Adt(target, _) = destination.kind() else {
        return None;
    };
    if method.krate != target.did().krate
        || conversion.def_id != tcx.trait_of_assoc(id)?
        || conversion.self_ty() != body.ty(expr)
        || conversion.args.type_at(1) != body.ty(array)
    {
        return None;
    }
    Some(map)
}

pub(crate) fn contains_tuple(value: Ty<'_>) -> bool {
    value.walk().filter_map(ty::GenericArg::as_type).any(
        |part| matches!(part.kind(), ty::Tuple(items) if !items.is_empty()),
    )
}

fn named_value<'tcx>(tcx: ty::TyCtxt<'tcx>, ty: Ty<'tcx>) -> Option<DefId> {
    let ty::Adt(adt, args) = *ty.kind() else {
        return None;
    };
    if contains_tuple(ty) || adt.is_union() {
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
    key: String,
    value: String,
    declarations: Vec<Declaration>,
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
    let mut declarations = Vec::new();
    if let ty::Adt(adt, _) = key_ty.kind() {
        declarations.push(Declaration::of(body.analysis, adt.did())?);
    } else if !key_ty.is_integral() {
        return None;
    }
    if let ty::Adt(..) = value_ty.kind() {
        declarations
            .push(Declaration::of(body.analysis, named_value(tcx, value_ty)?)?);
    } else if !value_ty.is_primitive() {
        return None;
    }
    let mut integers = HashSet::new();
    let mut keys = HashSet::new();
    let mut variants = Vec::new();
    for row in rows {
        let ExprKind::Tup([name, payload]) = row.kind else {
            return None;
        };
        if !direct(body, row)
            || !direct(body, name)
            || !direct(body, payload)
            || body.ty(payload) != value_ty
            || body.ty(name) != key_ty
        {
            return None;
        }
        if rows.len() == 1 {
            continue;
        }
        if let ExprKind::Lit(literal) = name.kind
            && let rustc_ast::LitKind::Int(value, _) = literal.node
            && integers.insert(value.get())
        {
            continue;
        }
        let _ = variant_key(tcx, key_ty)?;
        let member = variant(body, name, key_ty)?;
        if !keys.insert(member) {
            return None;
        }
        variants.push(Declaration::of(body.analysis, member)?);
    }
    let catalogue = Catalogue {
        array: body.analysis.site(array.span)?,
        key: with_no_trimmed_paths!(key_ty.to_string()),
        value: with_no_trimmed_paths!(value_ty.to_string()),
        declarations,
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
    let mapping = body.call(map)?;
    let receiver = call.receiver?;
    let extend = matches!(call.args, [input] if input.hir_id == map.hir_id)
        && tcx.trait_of_assoc(call.def).is_some_and(|id| {
            !id.is_local()
                && tcx.crate_name(id.krate).as_str() == "core"
                && tcx.item_name(id).as_str() == "Extend"
        })
        && tcx.item_name(call.def).as_str() == "extend";
    let array_map = extend
        && tcx.crate_name(mapping.def.krate).as_str() == "core"
        && tcx.trait_of_assoc(mapping.def).is_none()
        && tcx.item_name(mapping.def).as_str() == "map"
        && matches!(body.ty(mapping.receiver?).kind(), ty::Array(..));
    let adapter = iterator(body, &mapping)
        .is_some_and(|name| matches!(name.as_str(), "map" | "filter_map"));
    if (!extend && receiver.hir_id != map.hir_id)
        || !(array_map || adapter)
        || pair.span.from_expansion()
        || body.analysis.has_macro(expr.span)
        || [collect, map, expr].iter().any(|part| !direct(body, part))
    {
        return None;
    }
    let ty = if extend {
        body.ty(receiver).peel_refs()
    } else {
        body.ty(collect)
    };
    let operation = if extend {
        tcx.item_name(call.def)
    } else {
        iterator(body, &call)?
    };
    match operation.as_str() {
        "unzip" => (),
        "collect" | "extend" => {
            let target = collection(tcx, ty, sym::Result)
                .or_else(|| collection(tcx, ty, sym::Option))
                .map_or(ty, |args| args.type_at(0));
            let ty::Adt(adt, _) = target.kind() else {
                return None;
            };
            if !(tcx.is_diagnostic_item(sym::BTreeMap, adt.did())
                || tcx.is_diagnostic_item(sym::HashMap, adt.did())
                || body.analysis.external(adt.did())
                    && tcx.crate_name(adt.did().krate).as_str() == "enum_map"
                    && tcx.item_name(adt.did()).as_str() == "EnumMap")
            {
                return None;
            }
        }
        _ => return None,
    }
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
        let value = tcx.hir_body(closure.body).value.peel_blocks();
        let pair = if let Some(call) = body.call(value)
            && matches!(tcx.def_kind(call.def), DefKind::Ctor(..))
            && [
                tcx.lang_items().option_some_variant(),
                tcx.lang_items().result_ok_variant(),
            ]
            .contains(&tcx.opt_parent(call.def))
            && let [inner] = call.args
        {
            inner.peel_blocks()
        } else {
            value
        };
        if matches!(pair.kind, ExprKind::Tup([_, _])) {
            let proof = projection(body, expr, pair);
            body.analysis
                .prove((body.owner, pair.span), "map-pair", proof);
        }
    }
}
