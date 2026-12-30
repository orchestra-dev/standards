use rustc_hir::{Expr, ExprKind, Node, PatKind};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call, Mode, iterator};
use crate::enums::grouped;

fn is_result(tcx: TyCtxt<'_>, value: Ty<'_>) -> bool {
    matches!(value.peel_refs().kind(), ty::Adt(adt, _) if tcx.is_diagnostic_item(sym::Result, adt.did()))
}

fn flattened_item<'tcx>(
    body: &Body<'_, 'tcx>,
    call: &Call<'tcx>,
) -> Option<Ty<'tcx>> {
    let tcx = body.analysis.tcx;
    let receiver = body.checked.expr_ty_adjusted(call.first()?);
    let item = Ty::new_projection(
        tcx,
        ty::IsRigid::No,
        tcx.get_diagnostic_item(sym::IteratorItem)?,
        [receiver],
    );
    let env = ty::TypingEnv::post_typeck_through_borrowck(tcx, body.owner);
    tcx.try_normalize_erasing_regions(env, ty::Unnormalized::new(item))
        .ok()
}

fn integer_conversion<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let conv = body.call(value)?;
    let owner = tcx.trait_of_assoc(conv.def)?;
    let ty::Adt(_, args) = body.ty(value).kind() else {
        return None;
    };
    if !owner.is_local()
        && tcx.crate_name(owner.krate).as_str() == "core"
        && tcx.item_name(owner).as_str() == "TryFrom"
        && body.ty(conv.first()?).is_integral()
        && args.type_at(0).is_integral()
    {
        Some(())
    } else {
        None
    }
}

enum Loss {
    Failure,
    Integer,
}

fn discarded_error<'tcx>(
    body: &Body<'_, 'tcx>,
    callback: &'tcx Expr<'tcx>,
    method: Symbol,
) -> Option<Loss> {
    let tcx = body.analysis.tcx;
    let ok = Symbol::intern("result_ok_method");
    let function = body.initialized(callback);
    if let ty::FnDef(id, _) = body.ty(function).kind()
        && tcx.is_diagnostic_item(ok, *id)
    {
        return Some(Loss::Failure);
    }
    let ExprKind::Closure(closure) = function.kind else {
        return None;
    };
    let mut result = body.call(grouped(tcx.hir_body(closure.body).value))?;
    if result.inherent(tcx, sym::Option, sym::map) {
        result = body.call(result.first()?)?;
    }
    if !tcx.is_diagnostic_item(ok, result.def) {
        return None;
    }
    if method.as_str() == "filter_map"
        && integer_conversion(body, result.first()?).is_some()
    {
        Some(Loss::Integer)
    } else if method.as_str() == "filter_map"
        && let Some(conversion) = body.call(result.first()?)
        && let Some(owner) = tcx.trait_of_assoc(conversion.def)
        && tcx.is_diagnostic_item(sym::TryFrom, owner)
        && let ty::Adt(_, args) = body.ty(result.first()?).kind()
        && let ty::Adt(output, _) = args.type_at(0).kind()
        && !body.analysis.external(output.did())
        && matches!(body.ty(conversion.first()?).kind(), ty::Adt(input, _) if !body.analysis.external(input.did()))
    {
        None
    } else {
        Some(Loss::Failure)
    }
}

fn loss<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
    method: Symbol,
) -> Option<Loss> {
    let value = match method.as_str() {
        "flatten" => {
            if let Some(source) = body.call(body.initialized(call.first()?))
                && iterator(body, &source) == Some(sym::map)
                && let Some(discard) =
                    discarded_error(body, source.args.last()?, method)
            {
                return Some(discard);
            }
            flattened_item(body, call)?
        }
        "flat_map" => {
            if let Some(discard) =
                discarded_error(body, call.args.last()?, method)
            {
                return Some(discard);
            }
            let ty::Adt(_, args) = body.ty(expr).kind() else {
                return None;
            };
            args.types().nth(1)?
        }
        "filter_map" | "find_map" | "map_while" => {
            return discarded_error(body, call.args.last()?, method);
        }
        _ => return None,
    };
    if is_result(body.analysis.tcx, value) {
        Some(Loss::Failure)
    } else {
        None
    }
}

fn followed_by_last<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> bool {
    let Node::Expr(parent) = body.analysis.tcx.parent_hir_node(expr.hir_id)
    else {
        return false;
    };
    let Some(consumer) = body.call(parent) else {
        return false;
    };
    !parent.span.from_expansion()
        && iterator(body, &consumer) == Some(Symbol::intern("last"))
}

fn borrows_state(tcx: TyCtxt<'_>, closure: &rustc_hir::Closure<'_>) -> bool {
    tcx.closure_captures(closure.def_id).iter().any(|capture| {
        matches!(
            capture.info.capture_kind,
            ty::UpvarCapture::ByRef(
                ty::BorrowKind::Mutable | ty::BorrowKind::UniqueImmutable
            )
        )
    })
}

fn state<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
    method: Symbol,
) {
    let fold = matches!(method.as_str(), "fold" | "try_fold");
    if !fold && !matches!(method.as_str(), "map" | "filter_map" | "flat_map") {
        return;
    }
    let Some(callback) = call.args.last() else {
        return;
    };
    let ExprKind::Closure(closure) = body.initialized(callback).kind else {
        return;
    };
    let tcx = body.analysis.tcx;
    if fold
        && let [accumulator, _] = tcx.hir_body(closure.body).params
        && matches!(accumulator.pat.kind, PatKind::Wild)
    {
        body.record(expr.span, "fold-accumulator", "this fold discards its accumulator. Carry the state through each step or run ordered actions in a loop".into());
    } else if borrows_state(tcx, closure) {
        if method == sym::map && followed_by_last(body, expr) {
            body.record(expr.span, "map-last-state", "this map borrows changing state but only its final output survives. Carry the state and last output together through a fold or run every step in a loop".into());
        } else if body.analysis.mode == Mode::Inventory {
            body.record(expr.span, "model-iterator-state", format!("Iterator::{method} borrows changing state. Check which steps run, what survives an error and whether the step should take its state explicitly"));
        }
    }
}

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if body.analysis.mode == Mode::Inventory
        && let Some(id) = call.def.as_local()
        && matches!(
            tcx.def_kind(id),
            rustc_hir::def::DefKind::Fn | rustc_hir::def::DefKind::AssocFn
        )
        && matches!(body.ty(expr).kind(), ty::Adt(adt, _) if matches!(tcx.crate_name(adt.did().krate).as_str(), "alloc" | "std"))
    {
        let consumer =
            if let Node::Expr(parent) = tcx.parent_hir_node(expr.hir_id) {
                body.call(parent)
            } else {
                None
            };
        let iterates = matches!(consumer, Some(next)
            if matches!(next.first(), Some(first) if first.hir_id == expr.hir_id)
            && !next.def.is_local()
            && matches!(tcx.crate_name(next.def.krate).as_str(), "core" | "alloc" | "std")
            && matches!(tcx.opt_item_name(next.def), Some(name) if matches!(name.as_str(), "iter" | "into_iter")));
        *body.analysis.iterated.entry(id).or_insert(true) &= iterates;
    }
    if expr.span.from_expansion() {
        return;
    }
    let Some(method) = iterator(body, call) else {
        return;
    };
    if body.analysis.mode == Mode::Inventory
        && method.as_str() == "collect"
        && matches!(
            tcx.def_kind(body.owner),
            rustc_hir::def::DefKind::Fn | rustc_hir::def::DefKind::AssocFn
        )
        && !tcx.effective_visibilities(()).is_exported(body.owner)
        && tcx.hir_body_owned_by(body.owner).value.peel_blocks().hir_id
            == expr.hir_id
        && let ty::Adt(adt, _) = body.ty(expr).kind()
        && matches!(tcx.crate_name(adt.did().krate).as_str(), "alloc" | "std")
        && matches!(
            tcx.item_name(adt.did()).as_str(),
            "Vec"
                | "VecDeque"
                | "LinkedList"
                | "BTreeMap"
                | "BTreeSet"
                | "HashSet"
                | "HashMap"
                | "BinaryHeap"
        )
    {
        let _ = body.analysis.collections.insert(body.owner, expr.span);
    }
    if matches!(method.as_str(), "eq" | "ne" | "lt" | "le" | "gt" | "ge") {
        body.analysis.record_unique(
            (body.owner, expr.span),
            "iterator-comparison",
            Some(method.to_string()),
        );
    }
    match loss(body, expr, call, method) {
        Some(Loss::Integer) => body.record(expr.span, "filter-map-conversion", "An integer conversion drops every value that does not fit. Bound the input or collect a Result and propagate the error".into()),
        Some(Loss::Failure) => body.record(expr.span, "iterator-result-loss", "this iterator drops a Result error. Propagate the failure or match the errors that the search may skip".into()),
        None => (),
    }
    state(body, expr, call, method);
}
