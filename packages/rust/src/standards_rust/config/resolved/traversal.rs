use rustc_hir::def::DefKind;
use rustc_middle::{
    mir::interpret::GlobalId,
    ty::{self, AdtDef, TyCtxt},
};
use rustc_span::def_id::DefId;

use crate::analysis::{Body, Mode};

pub(crate) fn exhaustive(name: &str) -> bool {
    name == "ALL" || name.starts_with("ALL_BY_")
}

fn members(ty: ty::Ty<'_>) -> Option<AdtDef<'_>> {
    let (ty::Array(element, _) | ty::Slice(element)) = *ty.peel_refs().kind()
    else {
        return None;
    };
    let ty::Adt(adt, args) = *element.kind() else {
        return None;
    };
    if adt.is_enum()
        && !adt.is_variant_list_non_exhaustive()
        && args.is_empty()
        && !adt.variants().is_empty()
        && adt.variants().iter().all(|case| case.fields.is_empty())
    {
        Some(adt)
    } else {
        None
    }
}

pub(crate) struct Coverage<'tcx> {
    pub(crate) adt: AdtDef<'tcx>,
    pub(crate) errors: Vec<String>,
}

pub(crate) fn values<'tcx>(
    tcx: TyCtxt<'tcx>,
    id: DefId,
    ty: ty::Ty<'tcx>,
) -> Option<&'tcx [ty::Const<'tcx>]> {
    let constant = GlobalId {
        instance: ty::Instance::mono(tcx, id),
        promoted: None,
    };
    let valtree = tcx
        .eval_to_valtree(
            ty::TypingEnv::fully_monomorphized().as_query_input(constant),
        )
        .ok()?;
    ty::Value { ty, valtree }.try_to_branch()
}

pub(crate) fn coverage(tcx: TyCtxt<'_>, id: DefId) -> Option<Coverage<'_>> {
    if tcx.generics_of(id).count() != 0 {
        return None;
    }
    let ty = tcx.type_of(id).instantiate_identity().skip_norm_wip();
    let adt = members(ty)?;
    let values = values(tcx, id, ty)?;
    let mut counts = vec![0_usize; adt.variants().len()];
    for value in values {
        let key = value.try_to_value()?.destructure_adt_const().variant;
        counts[key.as_usize()] += 1;
    }
    let mut errors = Vec::new();
    for (case, count) in adt.variants().iter().zip(counts) {
        match count {
            0 => errors.push(format!("missing {}", case.name)),
            1 => {}
            _ => errors.push(format!("repeated {}", case.name)),
        }
    }
    Some(Coverage { adt, errors })
}

pub(crate) fn declaration(body: &mut Body<'_, '_>) {
    let tcx = body.analysis.tcx;
    let id = body.owner.to_def_id();
    if !matches!(tcx.def_kind(id), DefKind::Const | DefKind::AssocConst) {
        return;
    }
    let name = tcx.item_name(id);
    let rule = if exhaustive(name.as_str()) {
        "exhaustive-traversal"
    } else if name.as_str().ends_with("_ORDER")
        && body.analysis.mode == Mode::Inventory
    {
        "model-traversal"
    } else {
        return;
    };
    if let Some(Coverage { errors, .. }) = coverage(tcx, id)
        && !errors.is_empty()
    {
        let details = errors.join(", ");
        body.record(tcx.def_span(id), rule, format!("`{name}` has {details}. Include each variant once for a complete traversal. Keep intentional subsets and repeating schedules distinct"));
    }
}
