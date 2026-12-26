use rustc_hir::{
    Expr, ExprKind, MatchSource, Node, PatKind, StmtKind, def::Res,
};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{Symbol, def_id::DefId, sym};

use crate::analysis::{Body, Call, iterator};

#[derive(Clone, Copy, Eq, Ord, PartialEq, PartialOrd)]
enum Order {
    Arbitrary,
    Positional,
}

fn hash_source(tcx: TyCtxt<'_>, id: DefId) -> bool {
    if tcx.is_diagnostic_item(sym::HashMap, id)
        || tcx.is_diagnostic_item(sym::HashSet, id)
    {
        return true;
    }
    matches!(
        tcx.item_name(id).as_str(),
        "Iter"
            | "IterMut"
            | "IntoIter"
            | "Keys"
            | "IntoKeys"
            | "Values"
            | "ValuesMut"
            | "IntoValues"
            | "Drain"
            | "ExtractIf"
            | "Union"
            | "Intersection"
            | "Difference"
            | "SymmetricDifference"
    ) && [sym::HashMap, sym::HashSet]
        .into_iter()
        .filter_map(|name| tcx.get_diagnostic_item(name))
        .any(|collection| tcx.parent(collection) == tcx.parent(id))
}

fn order<'tcx>(tcx: TyCtxt<'tcx>, value: Ty<'tcx>) -> Option<Order> {
    let ty::Adt(adt, args) = value.peel_refs().kind() else {
        return None;
    };
    let id = adt.did();
    if hash_source(tcx, id) {
        return Some(Order::Arbitrary);
    }
    if id.krate != tcx.get_diagnostic_item(sym::Iterator)?.krate {
        return None;
    }
    let mut inputs = args.types();
    let first = inputs.next()?;
    match tcx.item_name(id).as_str() {
        "Map" | "Filter" | "FilterMap" | "Copied" | "Cloned" | "Fuse"
        | "Inspect" | "Peekable" | "Flatten" | "FlatMap" => order(tcx, first),
        "Chain" => order(tcx, first).max(order(tcx, inputs.next()?)),
        "Zip" => order(tcx, first)
            .or_else(|| order(tcx, inputs.next()?))
            .map(|_| Order::Positional),
        "Enumerate" | "Take" | "Skip" | "TakeWhile" | "SkipWhile"
        | "StepBy" | "MapWhile" | "Scan" => {
            order(tcx, first).map(|_| Order::Positional)
        }
        _ => None,
    }
}

fn sequence(tcx: TyCtxt<'_>, value: Ty<'_>) -> bool {
    let ty::Adt(adt, _) = value.peel_refs().kind() else {
        return false;
    };
    tcx.lang_items().string() == Some(adt.did())
        || [
            sym::Vec,
            Symbol::intern("VecDeque"),
            Symbol::intern("LinkedList"),
        ]
        .into_iter()
        .any(|name| tcx.is_diagnostic_item(name, adt.did()))
}

fn sorted_next<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let mut parents = tcx.hir_parent_iter(expr.hir_id);
    let (_, Node::LetStmt(local)) = parents.next()? else {
        return None;
    };
    let PatKind::Binding(_, id, _, None) = local.pat.kind else {
        return None;
    };
    let (_, Node::Stmt(stmt)) = parents.next()? else {
        return None;
    };
    let (_, Node::Block(block)) = parents.next()? else {
        return None;
    };
    let mut statements = block.stmts.iter();
    let _ = statements.find(|s| s.hir_id == stmt.hir_id)?;
    let StmtKind::Semi(sort) = statements.next()?.kind else {
        return None;
    };
    let call = body.call(sort)?;
    let receiver = call.receiver?;
    let ExprKind::Path(ref path) = receiver.kind else {
        return None;
    };
    if body.checked.qpath_res(path, receiver.hir_id) != Res::Local(id)
        || !matches!(tcx.item_name(call.def).as_str(), "sort" | "sort_unstable")
        || sort.span.from_expansion()
    {
        return None;
    }
    let implementation = tcx.impl_of_assoc(call.def)?;
    let target = tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip();
    if target.is_slice() && tcx.impl_opt_trait_ref(implementation).is_none() {
        Some(())
    } else {
        None
    }
}

fn collection<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    input: &'tcx Expr<'tcx>,
) -> Option<Order> {
    let tcx = body.analysis.tcx;
    let order = order(tcx, body.ty(input))?;
    if order == Order::Positional {
        return Some(order);
    }
    if sequence(tcx, body.ty(expr)) && sorted_next(body, expr).is_none() {
        return Some(order);
    }
    None
}

fn consumed<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) -> Option<Order> {
    let tcx = body.analysis.tcx;
    let input = call.first()?;
    let owner = tcx.trait_of_assoc(call.def)?;
    if tcx.is_diagnostic_item(sym::FromIterator, owner) {
        return collection(body, expr, input);
    }
    if tcx.item_name(call.def).as_str() == "extend"
        && owner.krate == tcx.get_diagnostic_item(sym::Iterator)?.krate
        && tcx.item_name(owner).as_str() == "Extend"
        && sequence(tcx, body.ty(input))
    {
        return order(tcx, body.ty(call.args.last()?));
    }
    match iterator(body, call)?.as_str() {
        "collect" => collection(body, expr, input),
        "next" | "nth" | "last" | "find" | "find_map" | "position"
        | "for_each" | "try_for_each" => order(tcx, body.ty(input)),
        _ => None,
    }
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    resolved: Option<&Call<'tcx>>,
) {
    let (span, dependency) =
        if let ExprKind::Match(input, [_], MatchSource::ForLoopDesugar) =
            expr.kind
        {
            let Some(source) = body.call(input).and_then(|call| call.first())
            else {
                return;
            };
            (source.span, order(body.analysis.tcx, body.ty(source)))
        } else {
            (
                expr.span,
                resolved.and_then(|call| consumed(body, expr, call)),
            )
        };
    if span.from_expansion() {
        return;
    }
    let message = match dependency {
        Some(Order::Arbitrary) => {
            "This operation follows the arbitrary iteration order of a standard hash collection. Establish the required order before using it"
        }
        Some(Order::Positional) => {
            "This iterator uses positions from a standard hash collection. Establish the required order before assigning positions or selecting entries"
        }
        None => return,
    };
    body.record(span, "hash-order", message.into());
}
