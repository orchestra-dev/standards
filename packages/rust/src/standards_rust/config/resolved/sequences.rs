use rustc_ast::LitKind;
use rustc_hir::{
    Expr, ExprKind, MatchSource, Node, PatKind, StmtKind, UnOp,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call};

fn enum_key<'tcx>(tcx: TyCtxt<'tcx>, map: Ty<'tcx>, key: Ty<'tcx>) -> bool {
    let ty::Adt(container, args) = map.peel_refs().kind() else {
        return false;
    };
    let id = container.did();
    !id.is_local()
        && tcx.crate_name(id.krate).as_str() == "enum_map"
        && tcx.item_name(id).as_str() == "EnumMap"
        && args.types().next() == Some(key)
}

fn constant_index(
    body: &Body<'_, '_>,
    container: &Expr<'_>,
    key: &Expr<'_>,
) -> Option<bool> {
    let tcx = body.analysis.tcx;
    let ty::Array(_, length) = body.ty(container).peel_refs().kind() else {
        return None;
    };
    let size = length.try_to_target_usize(tcx)?;
    let index = if let ExprKind::Lit(literal) = key.kind
        && let LitKind::Int(value, _) = literal.node
    {
        u64::try_from(value.get()).ok()?
    } else if let ExprKind::Path(ref path) = key.kind
        && let Res::Def(DefKind::Const, id) =
            body.checked.qpath_res(path, key.hir_id)
    {
        tcx.const_eval_poly(id).ok()?.try_to_target_usize(tcx)?
    } else {
        return None;
    };
    Some(index < size)
}

pub(crate) fn index(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    if let ExprKind::Index(container, key, _) = expr.kind
        && !expr.span.from_expansion()
        && constant_index(body, container, key) != Some(true)
        && !enum_key(body.analysis.tcx, body.ty(container), body.ty(key))
    {
        body.record(expr.span, "construct-expr-index", "this lookup can panic. Use get for partial access or an EnumMap with a total key".into());
    }
}

fn standard(tcx: TyCtxt<'_>, call: &Call<'_>) -> bool {
    !call.def.is_local()
        && matches!(
            tcx.crate_name(call.def.krate).as_str(),
            "core" | "alloc" | "std"
        )
}

fn sides<'tcx>(
    tcx: TyCtxt<'tcx>,
    call: &Call<'tcx>,
) -> Option<[&'tcx Expr<'tcx>; 2]> {
    if !standard(tcx, call)
        || tcx.opt_item_name(call.def)?.as_str() != "zip"
        || call.inherent(tcx, sym::Option, Symbol::intern("zip"))
    {
        return None;
    }
    match (call.receiver, call.args) {
        (Some(left), [right]) | (None, [left, right]) => Some([left, right]),
        _ => None,
    }
}

fn sequence<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> &'tcx Expr<'tcx> {
    let tcx = body.analysis.tcx;
    if let Some(call) = body.call(expr)
        && standard(tcx, &call)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "iter" | "iter_mut" | "into_iter"
        )
        && let Some(value) = call.first()
    {
        return value.peel_borrows();
    }
    expr.peel_borrows()
}

fn length<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<ty::Const<'tcx>> {
    let value = sequence(body, expr);
    if let ty::Array(_, length) = body.ty(value).peel_refs().kind() {
        return Some(*length);
    }
    let call = body.call(value)?;
    let tcx = body.analysis.tcx;
    if let Some(id) = tcx.trait_of_assoc(call.def)
        && tcx.is_diagnostic_item(sym::Iterator, id)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "map" | "copied" | "cloned"
        )
    {
        return length(body, call.first()?);
    }
    let [left, right] = sides(tcx, &call)?;
    let size = length(body, left)?;
    if size == length(body, right)? {
        Some(size)
    } else {
        None
    }
}

fn starts_at_zero(expr: &Expr<'_>) -> bool {
    matches!(expr.kind, ExprKind::Struct(_, [field], _) if matches!(field.expr.kind, ExprKind::Lit(literal) if matches!(literal.node, LitKind::Int(value, _) if value.get() == 0)))
}

fn slot_write<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    left: &'tcx Expr<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let slots = body.call(left)?;
    if !standard(tcx, &slots) || tcx.item_name(slots.def).as_str() != "iter_mut"
    {
        return None;
    }
    let Node::Expr(input) = tcx.parent_hir_node(expr.hir_id) else {
        return None;
    };
    let Node::Expr(outer) = tcx.parent_hir_node(input.hir_id) else {
        return None;
    };
    let ExprKind::Match(_, [arm], MatchSource::ForLoopDesugar) = outer.kind
    else {
        return None;
    };
    let ExprKind::Loop(desugared, ..) = arm.body.kind else {
        return None;
    };
    let [advance] = desugared.stmts else {
        return None;
    };
    let StmtKind::Expr(next) = advance.kind else {
        return None;
    };
    let ExprKind::Match(_, [_, step], MatchSource::ForLoopDesugar) = next.kind
    else {
        return None;
    };
    let PatKind::Struct(_, [pair], _) = step.pat.kind else {
        return None;
    };
    let PatKind::Tuple([first, _], _) = pair.pat.kind else {
        return None;
    };
    let PatKind::Binding(_, slot, _, None) = first.kind else {
        return None;
    };
    let ExprKind::Block(block, _) = step.body.kind else {
        return None;
    };
    let write = match (block.stmts, block.expr) {
        ([statement], None) => match statement.kind {
            StmtKind::Semi(value) | StmtKind::Expr(value) => value,
            StmtKind::Let(_) | StmtKind::Item(_) => return None,
        },
        ([], Some(value)) => value,
        _ => return None,
    };
    let (ExprKind::Assign(place, _, _) | ExprKind::AssignOp(_, place, _)) =
        write.kind
    else {
        return None;
    };
    let ExprKind::Unary(UnOp::Deref, binding) = place.kind else {
        return None;
    };
    if body.immutable_local(binding) == Some(slot) {
        Some(())
    } else {
        None
    }
}

pub(crate) fn pairing<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if expr.span.from_expansion() {
        return;
    }
    let Some([left, right]) = sides(body.analysis.tcx, call) else {
        return;
    };
    if length(body, expr).is_some() {
        return;
    }
    let tcx = body.analysis.tcx;
    for (counter, values) in [(left, right), (right, left)] {
        if let Some(limit) =
            crate::admission::narrow_counter(tcx, body.ty(counter))
            && let source = body.ty(sequence(body, values)).peel_refs()
            && (matches!(source.kind(), ty::Slice(_) | ty::Array(..))
                || matches!(source.kind(), ty::Adt(adt,_) if tcx.is_diagnostic_item(sym::Vec, adt.did())))
            && !matches!(length(body, values).and_then(|size| size.try_to_target_usize(tcx)), Some(size) if size < limit && starts_at_zero(counter))
        {
            body.record(expr.span, "narrow-zip-counter", "An open-ended counter can overflow before zip stops. Enumerate the sequence and check each index conversion".into());
        }
    }
    if slot_write(body, expr, left).is_some() {
        return;
    }
    for counter in [left, right] {
        let ty::Adt(range, args) = body.ty(counter).kind() else {
            continue;
        };
        let items = tcx.lang_items();
        if [
            items.range_from_struct(),
            items.range_struct(),
            items.range_inclusive_struct(),
        ]
        .contains(&Some(range.did()))
            && args.type_at(0).is_integral()
            && matches!(counter.kind, ExprKind::Struct(..) | ExprKind::Call(..))
        {
            return;
        }
    }
    if let rustc_hir::Node::Expr(parent) = tcx.parent_hir_node(expr.hir_id)
        && let Some(next) = body.call(parent)
        && let Some(method) = crate::analysis::iterator(body, &next)
        && matches!(method.as_str(), "all" | "any" | "position" | "rposition")
        && let [argument] = next.args
        && let ExprKind::Closure(closure) = argument.kind
        && let callback = tcx.hir_body(closure.body)
        && let [param] = callback.params
        && let rustc_hir::PatKind::Tuple([first, second], _) = param.pat.kind
        && let rustc_hir::PatKind::Binding(_, a, _, None) = first.kind
        && let rustc_hir::PatKind::Binding(_, b, _, None) = second.kind
        && let ExprKind::Binary(op, x, y) =
            crate::enums::grouped(callback.value).kind
        && op.node.is_comparison()
        && let ExprKind::Path(ref xp) = x.kind
        && let ExprKind::Path(ref yp) = y.kind
        && let checked = tcx.typeck_body(closure.body)
        && let Res::Local(u) = checked.qpath_res(xp, x.hir_id)
        && let Res::Local(v) = checked.qpath_res(yp, y.hir_id)
        && ((u == a && v == b) || (v == a && u == b))
    {
        return;
    }
    body.record(expr.span, "zip-pairs-by-position", "zip stops at the shorter input. Store related values together or pair arrays of the same length".into());
}
