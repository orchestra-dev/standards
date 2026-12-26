use rustc_hir::{Expr, ExprKind, Node, PatKind};
use rustc_middle::ty::{self, TyCtxt};

use crate::analysis::{Body, Call};

fn ignored_tail<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    if call.def.is_local()
        || tcx.crate_name(call.def.krate).as_str() != "core"
        || tcx.item_name(call.def).as_str() != "as_chunks"
    {
        return None;
    }
    let raw = call.first()?;
    let ExprKind::Path(ref path) = raw.kind else {
        return None;
    };
    let rustc_hir::def::Res::Local(binding) =
        body.checked.qpath_res(path, raw.hir_id)
    else {
        return None;
    };
    let params = tcx.hir_body_owned_by(body.owner).params;
    if !params.iter().any(|param| {
        matches!(param.pat.kind, PatKind::Binding(_,id,_,None) if id == binding)
    }) {
        return None;
    }
    let ty::Slice(byte) = body.ty(raw).peel_refs().kind() else {
        return None;
    };
    if !matches!(byte.kind(), ty::Uint(ty::UintTy::U8)) {
        return None;
    }
    let ty::Tuple(parts) = body.ty(expr).kind() else {
        return None;
    };
    let ty::Slice(record) = parts.first()?.peel_refs().kind() else {
        return None;
    };
    let ty::Array(_, len) = record.kind() else {
        return None;
    };
    if len.try_to_target_usize(tcx)? < 2 {
        return None;
    }
    let parent_node = tcx.parent_hir_node(expr.hir_id);
    if let Node::LetStmt(local) = parent_node
        && matches!(local.pat.kind, PatKind::Tuple([_, rest], _) if matches!(rest.kind, PatKind::Wild))
    {
        return Some(());
    }
    let Node::Expr(parent) = parent_node else {
        return None;
    };
    let ExprKind::Field(_, field) = parent.kind else {
        return None;
    };
    if field.name.as_str() != "0" {
        return None;
    }
    if let Node::Expr(choice) = tcx.parent_hir_node(parent.hir_id)
        && let Some(access) = body.call(choice)
        && matches!(access.receiver,Some(value) if value.hir_id == parent.hir_id)
        && tcx.crate_name(access.def.krate).as_str() == "core"
        && tcx.item_name(access.def).as_str() == "get"
    {
        return None;
    }
    Some(())
}

pub(crate) fn operation<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if expr.span.from_expansion()
        || body.analysis.tcx.opt_item_name(call.def).is_none()
    {
        return;
    }
    if ignored_tail(body, expr, call).is_some() {
        body.record(expr.span, "partial-byte-record", "The record reader ignores a possible trailing partial record. Match an empty remainder before processing the records".into());
    }
}

pub(crate) fn narrow_counter(tcx: TyCtxt<'_>, ty: ty::Ty<'_>) -> Option<u64> {
    let ty::Adt(range, args) = ty.kind() else {
        return None;
    };
    if Some(range.did()) != tcx.lang_items().range_from_struct() {
        return None;
    }
    let item = args.type_at(0).kind();
    if matches!(item, ty::Uint(ty::UintTy::U8)) {
        Some(u64::from(u8::MAX))
    } else if matches!(item, ty::Uint(ty::UintTy::U16)) {
        Some(u64::from(u16::MAX))
    } else if matches!(item, ty::Int(ty::IntTy::I8)) {
        Some(127)
    } else if matches!(item, ty::Int(ty::IntTy::I16)) {
        Some(32767)
    } else {
        None
    }
}
