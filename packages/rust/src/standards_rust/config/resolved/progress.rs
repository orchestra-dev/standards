use rustc_ast::LitKind;
use rustc_hir::{Expr, ExprKind, HirId, Node, PatKind, def::Res};
use rustc_middle::ty;
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call};
use crate::enums::grouped;

fn origin<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &Expr<'tcx>,
    name: Symbol,
    output: Res,
) -> Option<HirId> {
    let binding = body.immutable_local(value)?;
    let mut parents = body.analysis.tcx.hir_parent_iter(binding);
    let (_, Node::PatField(field)) = parents.next()? else {
        return None;
    };
    let (id, Node::Pat(record)) = parents.next()? else {
        return None;
    };
    let PatKind::Struct(ref path, ..) = record.kind else {
        return None;
    };
    if field.ident.name == name && body.checked.qpath_res(path, id) == output {
        Some(id)
    } else {
        None
    }
}

fn increment<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    let call = body.call(value)?;
    let (Some(base), [amount]) = (call.receiver, call.args) else {
        return None;
    };
    let tcx = body.analysis.tcx;
    if body.ty(base).is_integral()
        && !call.def.is_local()
        && tcx.crate_name(call.def.krate).as_str() == "core"
        && matches!(
            tcx.item_name(call.def).as_str(),
            "saturating_add" | "wrapping_add"
        )
        && matches!(amount.kind, ExprKind::Lit(lit)
            if matches!(lit.node, LitKind::Int(n, _) if n.get() == 1))
    {
        Some(base)
    } else {
        None
    }
}

fn paired<'tcx>(
    body: &Body<'_, 'tcx>,
    map: &Call<'tcx>,
) -> Option<(Symbol, Symbol)> {
    let tcx = body.analysis.tcx;
    if !map.inherent(tcx, sym::Option, sym::map) {
        return None;
    }
    let step = body.call(map.first()?)?;
    let old = step.first()?;
    let ExprKind::Closure(closure) = map.args.last()?.kind else {
        return None;
    };
    let next = tcx.hir_body(closure.body);
    let [param] = next.params else {
        return None;
    };
    let PatKind::Binding(_, new, _, None) = param.pat.kind else {
        return None;
    };
    if !matches!(body.ty(old).kind(), ty::Adt(..))
        || body.ty(old) != body.checked.pat_ty(param.pat)
    {
        return None;
    }
    let record = grouped(next.value);
    let ExprKind::Struct(path, fields, _) = record.kind else {
        return None;
    };
    let output = body.checked.qpath_res(path, record.hir_id);
    let cursor = fields
        .iter()
        .find(|field| body.immutable_local(field.expr) == Some(new))?;
    let from = origin(body, old, cursor.ident.name, output)?;
    for field in fields {
        if let Some(base) = increment(body, field.expr)
            && origin(body, base, field.ident.name, output) == Some(from)
        {
            return Some((field.ident.name, cursor.ident.name));
        }
    }
    None
}

pub(crate) fn update<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if let Some((age, cursor)) = paired(body, call) {
        body.record(expr.span, "model-restored-progress", format!("`{age}` increments as `{cursor}` advances. If both measure the same progress, derive one or check their agreement on restore, including saturation and wraparound. Keep independent clocks separate"));
    }
}
