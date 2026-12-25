use std::cmp::Ordering;

use rustc_hir::{
    BinOpKind, Expr, ExprKind, HirId,
    def::{DefKind, Res},
};
use rustc_middle::ty;
use rustc_span::Symbol;

use crate::analysis::{Body, Mode};
use crate::tables::Predicate;

fn independent<'tcx>(
    body: &Body<'_, 'tcx>,
    input: &'tcx Expr<'tcx>,
    row: HirId,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let base = if let Some(get) = body.call(input) {
        let receiver = get.receiver?;
        let ty::Adt(adt, _) = body.ty(receiver).kind() else {
            return None;
        };
        if !adt.is_struct()
            || adt.non_enum_variant().fields.len() != 1
            || body.checked.expr_ty_adjusted(receiver) != body.ty(receiver)
            || !get.args.is_empty()
            || tcx.item_name(get.def).as_str() != "get"
            || !tcx.is_const_fn(get.def)
            || tcx.trait_of_assoc(get.def).is_some()
        {
            return None;
        }
        receiver
    } else {
        input
    };
    if body.immutable_local(base)? == row {
        return None;
    }
    Some(())
}

struct Column {
    index: usize,
    name: Symbol,
    order: Ordering,
}

fn column<'tcx>(
    body: &Body<'_, 'tcx>,
    find: &Predicate<'tcx>,
    element: ty::Ty<'tcx>,
) -> Option<Column> {
    let ExprKind::Binary(op, left, right) = find.test.kind else {
        return None;
    };
    if !body.ty(left).is_integral() || body.ty(left) != body.ty(right) {
        return None;
    }
    let (input, limit) = if matches!(op.node, BinOpKind::Lt | BinOpKind::Le) {
        (left, right)
    } else if matches!(op.node, BinOpKind::Gt | BinOpKind::Ge) {
        (right, left)
    } else {
        return None;
    };
    let (field, value, order) = if matches!(limit.kind, ExprKind::Field(..)) {
        (limit, input, Ordering::Less)
    } else {
        (input, limit, Ordering::Greater)
    };
    let ExprKind::Field(receiver, name) = field.kind else {
        return None;
    };
    if body.immutable_local(receiver)? != find.row
        || body.checked.expr_ty_adjusted(receiver).peel_refs() != element
    {
        return None;
    }
    independent(body, value, find.row)?;
    Some(Column {
        index: body.checked.opt_field_index(field.hir_id)?.as_usize(),
        name: name.name,
        order,
    })
}

#[derive(Eq, Ord, PartialEq, PartialOrd)]
enum Bound {
    Signed(i128),
    Unsigned(u128),
}

fn bound(row: ty::Const<'_>, index: usize) -> Option<Bound> {
    let fields = row.try_to_value()?.try_to_branch()?;
    let field = fields.get(index)?.try_to_value()?;
    if !field.ty.is_integral() {
        return None;
    }
    let scalar = field.try_to_leaf()?;
    Some(if field.ty.is_signed() {
        Bound::Signed(scalar.to_int(scalar.size()))
    } else {
        Bound::Unsigned(scalar.to_uint(scalar.size()))
    })
}

pub(crate) fn check<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    find: &Predicate<'tcx>,
) {
    let tcx = body.analysis.tcx;
    let ExprKind::Path(ref path) = find.rows.kind else {
        return;
    };
    let Res::Def(DefKind::Const | DefKind::AssocConst, id) =
        body.checked.qpath_res(path, find.rows.hir_id)
    else {
        return;
    };
    let ty = body.ty(find.rows);
    let (ty::Array(element, _) | ty::Slice(element)) = ty.peel_refs().kind()
    else {
        return;
    };
    if !id.is_local()
        || tcx.generics_of(id).count() != 0
        || !matches!(element.kind(), ty::Adt(adt, _) if adt.is_struct())
    {
        return;
    }
    let Some(column) = column(body, find, *element) else {
        return;
    };
    let Some(rows) = crate::traversal::values(tcx, id, ty) else {
        return;
    };
    let table = tcx.item_name(id);
    let field = column.name;
    let order = if column.order == Ordering::Less {
        "increasing"
    } else {
        "decreasing"
    };
    let mut previous = None;
    for (index, row) in rows.iter().enumerate() {
        let Some(value) = bound(*row, column.index) else {
            return;
        };
        if let Some(before) = previous
            && Bound::cmp(&before, &value) != column.order
        {
            body.record(expr.span, "threshold-order", format!("In `{table}`, row {} is shadowed by row {index}. Keep `{field}` strictly {order} for this first-match comparison", index + 1));
            return;
        }
        previous = Some(value);
    }
    if body.analysis.mode == Mode::Inventory && !rows.is_empty() {
        body.record(expr.span, "model-threshold-boundaries", format!("Test the selected result on both sides of each `{field}` threshold in `{table}`, including equality and the final fallback. Use independent expectations"));
    }
}
