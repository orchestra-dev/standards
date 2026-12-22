use rustc_hir::{
    Expr, ExprKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, AdtDef};
use rustc_span::{Symbol, sym};
use std::collections::HashSet;

use crate::analysis::Body;
use crate::enums::{grouped, unit_enum, variant};

fn all_cases<'tcx>(
    body: &Body<'_, 'tcx>,
    table: &'tcx Expr<'tcx>,
    output: AdtDef<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let ExprKind::Path(ref path) = table.kind else {
        return None;
    };
    let Res::Def(DefKind::Const | DefKind::AssocConst, id) =
        body.checked.qpath_res(path, table.hir_id)
    else {
        return None;
    };
    if tcx.item_name(id).as_str() != "ALL" {
        return None;
    }
    let source = tcx.hir_maybe_body_owned_by(id.as_local()?)?;
    let ExprKind::Array(rows) = grouped(source.value).peel_borrows().kind
    else {
        return None;
    };
    if rows.len() != output.variants().len() || rows.len() < 2 {
        return None;
    }
    let checked = tcx.typeck_body(source.id());
    let mut seen = HashSet::new();
    for row in rows {
        let ExprKind::Path(ref row_path) = row.kind else {
            return None;
        };
        let resolved = checked.qpath_res(row_path, row.hir_id);
        if !seen.insert(variant(tcx, output, resolved)?) {
            return None;
        }
    }
    Some(())
}

fn quantity<'tcx>(
    body: &Body<'_, 'tcx>,
    index: &'tcx Expr<'tcx>,
) -> Option<Symbol> {
    let tcx = body.analysis.tcx;
    let conversion = body.call(body.initialized(index))?;
    let [inner] = conversion.args else {
        return None;
    };
    if !tcx.is_diagnostic_item(sym::From, tcx.trait_of_assoc(conversion.def)?)
        || !body.ty(inner).is_integral()
        || !matches!(body.ty(index).kind(), ty::Uint(ty::UintTy::Usize))
    {
        return None;
    }
    let access = body.call(body.initialized(inner))?;
    let receiver = access.receiver?;
    let ty::Adt(input, _) = body.ty(receiver).peel_refs().kind() else {
        return None;
    };
    if !input.is_struct()
        || input.non_enum_variant().fields.len() != 1
        || !access.args.is_empty()
        || tcx.item_name(access.def).as_str() != "get"
        || tcx.trait_of_assoc(access.def).is_some()
    {
        return None;
    }
    Some(tcx.item_name(input.did()))
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if !expr.span.from_expansion()
        && let Some(fallback) = body.call(expr)
        && fallback.inherent(tcx, sym::Option, Symbol::intern("unwrap_or"))
        && let Some(output) = unit_enum(body.ty(expr))
        && let Some(copy) = fallback
            .receiver
            .and_then(|value| body.call(body.initialized(value)))
        && copy.inherent(tcx, sym::Option, Symbol::intern("copied"))
        && let Some(lookup) = copy
            .receiver
            .and_then(|value| body.call(body.initialized(value)))
        && !lookup.def.is_local()
        && tcx.crate_name(lookup.def.krate).as_str() == "core"
        && tcx.item_name(lookup.def).as_str() == "get"
        && let (Some(table), [index]) = (lookup.receiver, lookup.args)
        && let Some(input) = quantity(body, index)
        && all_cases(body, body.initialized(table), output).is_some()
    {
        let name = tcx.item_name(output.did());
        body.record(expr.span, "explicit-mapping", format!("Indexing ALL makes the mapping from {input} depend on the order and count of {name} variants. Match the quantity or name a table for this mapping"));
    }
}
