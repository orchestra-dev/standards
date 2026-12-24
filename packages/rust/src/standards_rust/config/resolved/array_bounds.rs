use rustc_ast::LitKind;
use rustc_hir::{
    BinOpKind, Expr, ExprKind, StructTailExpr, UnOp,
    def::{DefKind, Res},
    def_id::DefId,
};
use rustc_middle::{
    mir::interpret::GlobalId,
    ty::{
        self, Ty,
        adjustment::{Adjust, DerefAdjustKind, PointerCoercion},
    },
};
use rustc_span::sym;

use crate::analysis::Body;

const PROOF_DEPTH: u8 = 16;
const KEY_COUNT: u64 = 1024;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) struct Bounds {
    width: u64,
    start: u64,
    end: u64,
}

pub(crate) enum IndexProof {
    Constant,
    Layout(Bounds),
}

#[derive(Clone, Copy)]
enum Bound {
    Scalar(u64),
    Layout(u64),
}

impl Bound {
    const fn value(self) -> u64 {
        match self {
            Self::Scalar(value) | Self::Layout(value) => value,
        }
    }
}

fn width<'tcx>(body: &Body<'_, 'tcx>, ty: Ty<'tcx>) -> Option<u64> {
    let ty::Array(_, length) = ty.peel_refs().kind() else {
        return None;
    };
    length.try_to_target_usize(body.analysis.tcx)
}

fn is_native(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    if let ExprKind::Unary(UnOp::Deref, _) = expr.kind
        && body.checked.type_dependent_def_id(expr.hir_id).is_some()
    {
        return false;
    }
    body.checked.expr_adjustments(expr).iter().all(|step| {
        matches!(
            step.kind,
            Adjust::Deref(DerefAdjustKind::Builtin)
                | Adjust::Borrow(_)
                | Adjust::Pointer(PointerCoercion::Unsize)
        )
    })
}

fn is_scalar_index(
    body: &Body<'_, '_>,
    expr: &Expr<'_>,
    key: &Expr<'_>,
) -> bool {
    body.ty(key) == body.analysis.tcx.types.usize
        && body.checked.type_dependent_def_id(expr.hir_id).is_none()
}

fn range_index(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<DefId> {
    let tcx = body.analysis.tcx;
    let method = body.checked.type_dependent_def_id(expr.hir_id)?;
    let lang = tcx.lang_items();
    let interface = tcx.trait_of_assoc(method)?;
    if Some(interface) != lang.index_trait()
        && Some(interface) != lang.index_mut_trait()
    {
        return None;
    }
    let env = ty::TypingEnv::post_analysis_no_rigid_aliases(
        tcx,
        body.owner.to_def_id(),
    );
    let args = body.checked.node_args(expr.hir_id);
    let instance = ty::Instance::try_resolve(tcx, env, method, args).ok()??;
    let implementation = tcx.impl_of_assoc(instance.def_id())?;
    let receiver = tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip();
    if implementation.krate == interface.krate
        && matches!(receiver.kind(), ty::Array(..) | ty::Slice(_))
    {
        Some(implementation)
    } else {
        None
    }
}

fn constant(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<DefId> {
    let ExprKind::Path(path) = &expr.kind else {
        return None;
    };
    let Res::Def(DefKind::Const, def) =
        body.checked.qpath_res(path, expr.hir_id)
    else {
        return None;
    };
    if body.analysis.tcx.generics_of(def).count() == 0 {
        Some(def)
    } else {
        None
    }
}

fn is_key_array<'tcx>(body: &Body<'_, 'tcx>, ty: Ty<'tcx>, limit: u64) -> bool {
    let ty::Array(element, _) = ty.kind() else {
        return ty == body.analysis.tcx.types.usize && limit > 0;
    };
    let Some(count) = width(body, ty) else {
        return false;
    };
    count > 0 && count <= limit && is_key_array(body, *element, limit / count)
}

fn array_tree<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fuel: u8,
) -> Option<ty::ValTree<'tcx>> {
    if let ExprKind::Index(..) = expr.kind {
        return project(body, expr, fuel);
    }
    if !is_key_array(body, body.ty(expr), KEY_COUNT) {
        return None;
    }
    let tcx = body.analysis.tcx;
    let def = constant(body, expr)?;
    let id = GlobalId {
        instance: ty::Instance::mono(tcx, def),
        promoted: None,
    };
    let env = ty::TypingEnv::post_analysis_no_rigid_aliases(tcx, def);
    tcx.const_eval_global_id_for_typeck(env, id, expr.span)
        .ok()?
        .ok()
}

fn project<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fuel: u8,
) -> Option<ty::ValTree<'tcx>> {
    let remaining = fuel.checked_sub(1)?;
    let ExprKind::Index(container, key, _) = expr.kind else {
        return None;
    };
    if !is_scalar_index(body, expr, key) || !is_native(body, container) {
        return None;
    }
    let ty::Array(_, length) = body.ty(container).kind() else {
        return None;
    };
    let size = length.try_to_target_usize(body.analysis.tcx)?;
    let index = value(body, key, remaining)?.value();
    if index >= size {
        return None;
    }
    if let ExprKind::Array(items) = container.kind {
        let selected = items.get(usize::try_from(index).ok()?)?;
        let element = value(body, selected, remaining)?.value();
        let tcx = body.analysis.tcx;
        let scalar = ty::ScalarInt::try_from_uint(
            u128::from(element),
            tcx.data_layout.pointer_size(),
        )?;
        return Some(ty::ValTree::from_scalar_int(tcx, scalar));
    }
    tree_element(array_tree(body, container, remaining)?, index, size)
}

fn tree_element(
    tree: ty::ValTree<'_>,
    index: u64,
    size: u64,
) -> Option<ty::ValTree<'_>> {
    let ty::ValTreeKind::Branch(items) = **tree else {
        return None;
    };
    if u64::try_from(items.len()).ok()? != size {
        return None;
    }
    Some(
        items
            .get(usize::try_from(index).ok()?)?
            .try_to_value()?
            .valtree,
    )
}

fn leaf<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fuel: u8,
) -> Option<Bound> {
    let tcx = body.analysis.tcx;
    if let ExprKind::Lit(literal) = expr.kind
        && let LitKind::Int(number, _) = literal.node
    {
        return Some(Bound::Scalar(u64::try_from(number.get()).ok()?));
    }
    if let ExprKind::Index(..) = expr.kind {
        let leaf = ty::Value {
            ty: tcx.types.usize,
            valtree: project(body, expr, fuel)?,
        };
        return Some(Bound::Layout(leaf.try_to_target_usize(tcx)?));
    }
    if let ExprKind::MethodCall(_, receiver, [], _) = expr.kind
        && let Some(method) = tcx.lang_items().slice_len_fn()
        && body.checked.type_dependent_def_id(expr.hir_id) == Some(method)
        && is_native(body, receiver)
    {
        return Some(Bound::Layout(width(body, body.ty(receiver))?));
    }
    let scalar = tcx.const_eval_poly(constant(body, expr)?).ok()?;
    Some(Bound::Scalar(scalar.try_to_target_usize(tcx)?))
}

fn arithmetic<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fuel: u8,
) -> Option<Bound> {
    let ExprKind::Binary(op, lhs, rhs) = expr.kind else {
        return None;
    };
    let None = body.checked.type_dependent_def_id(expr.hir_id) else {
        return None;
    };
    let left = value(body, lhs, fuel)?;
    let right = value(body, rhs, fuel)?;
    let number = match op.node {
        BinOpKind::Add => left.value().checked_add(right.value()),
        BinOpKind::Sub => left.value().checked_sub(right.value()),
        BinOpKind::Mul => left.value().checked_mul(right.value()),
        BinOpKind::Div
        | BinOpKind::Rem
        | BinOpKind::And
        | BinOpKind::Or
        | BinOpKind::BitXor
        | BinOpKind::BitAnd
        | BinOpKind::BitOr
        | BinOpKind::Shl
        | BinOpKind::Shr
        | BinOpKind::Eq
        | BinOpKind::Lt
        | BinOpKind::Le
        | BinOpKind::Ne
        | BinOpKind::Ge
        | BinOpKind::Gt => None,
    }?;
    match (left, right) {
        (Bound::Scalar(_), Bound::Scalar(_)) => Some(Bound::Scalar(number)),
        (Bound::Layout(_), _) | (_, Bound::Layout(_)) => {
            Some(Bound::Layout(number))
        }
    }
}

fn value<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fuel: u8,
) -> Option<Bound> {
    let remaining = fuel.checked_sub(1)?;
    let scalar = expr.peel_drop_temps();
    let tcx = body.analysis.tcx;
    if body.ty(scalar) != tcx.types.usize {
        return None;
    }
    let exact = if let ExprKind::Binary(..) = scalar.kind {
        arithmetic(body, scalar, remaining)?
    } else {
        leaf(body, scalar, remaining)?
    };
    if u128::from(exact.value())
        <= tcx.data_layout.pointer_size().unsigned_int_max()
    {
        Some(exact)
    } else {
        None
    }
}

struct Endpoints {
    start: Bound,
    end: Bound,
}

impl Endpoints {
    fn inclusive(self) -> Option<Self> {
        if self.start.value() > self.end.value() {
            return None;
        }
        let after = self.end.value().checked_add(1)?;
        let end = match self.end {
            Bound::Scalar(_) => Bound::Scalar(after),
            Bound::Layout(_) => Bound::Layout(after),
        };
        Some(Self { end, ..self })
    }

    const fn checked(self, width: u64) -> Option<Bounds> {
        let start = self.start.value();
        let end = self.end.value();
        if start <= end
            && end <= width
            && matches!(
                (self.start, self.end),
                (Bound::Layout(_), _) | (_, Bound::Layout(_))
            )
        {
            Some(Bounds { width, start, end })
        } else {
            None
        }
    }
}

fn endpoints<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    width: u64,
) -> Option<Endpoints> {
    let tcx = body.analysis.tcx;
    let lang = tcx.lang_items();
    let ty::Adt(adt, _) = body.ty(expr).kind() else {
        return None;
    };
    let kind = Some(adt.did());
    let endpoint = |bound_expr| value(body, bound_expr, PROOF_DEPTH);
    if let ExprKind::Struct(_, fields, StructTailExpr::None) = expr.kind {
        return match fields {
            [start, end]
                if kind == lang.range_struct()
                    && start.ident.name == sym::start
                    && end.ident.name == sym::end =>
            {
                Some(Endpoints {
                    start: endpoint(start.expr)?,
                    end: endpoint(end.expr)?,
                })
            }
            [start]
                if kind == lang.range_from_struct()
                    && start.ident.name == sym::start =>
            {
                Some(Endpoints {
                    start: endpoint(start.expr)?,
                    end: Bound::Scalar(width),
                })
            }
            [end]
                if kind == lang.range_to_struct()
                    && end.ident.name == sym::end =>
            {
                Some(Endpoints {
                    start: Bound::Scalar(0),
                    end: endpoint(end.expr)?,
                })
            }
            [end]
                if kind == lang.range_to_inclusive_struct()
                    && end.ident.name == sym::end =>
            {
                Endpoints {
                    start: Bound::Scalar(0),
                    end: endpoint(end.expr)?,
                }
                .inclusive()
            }
            _ => None,
        };
    }
    let call = body.call(expr)?;
    let [start, end] = call.args else { return None };
    if kind != lang.range_inclusive_struct()
        || Some(call.def) != lang.range_inclusive_new_method()
    {
        return None;
    }
    Endpoints {
        start: endpoint(start)?,
        end: endpoint(end)?,
    }
    .inclusive()
}

pub(crate) fn proof<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<IndexProof> {
    let ExprKind::Index(container, key, _) = expr.kind else {
        return None;
    };
    if !is_native(body, container) {
        return None;
    }
    let size = width(body, body.ty(container))?;
    if is_scalar_index(body, expr, key) {
        return scalar_index(body, key, size);
    }
    let range = endpoints(body, key.peel_drop_temps(), size)?.checked(size)?;
    let _ = range_index(body, expr)?;
    Some(IndexProof::Layout(range))
}

fn scalar_index<'tcx>(
    body: &Body<'_, 'tcx>,
    key: &'tcx Expr<'tcx>,
    width: u64,
) -> Option<IndexProof> {
    let bound = value(body, key, PROOF_DEPTH)?;
    let index = bound.value();
    if index >= width {
        return None;
    }
    match bound {
        Bound::Scalar(_)
            if matches!(key.kind, ExprKind::Lit(..) | ExprKind::Path(..)) =>
        {
            Some(IndexProof::Constant)
        }
        Bound::Scalar(_) => None,
        Bound::Layout(_) => Some(IndexProof::Layout(Bounds {
            width,
            start: index,
            end: index.checked_add(1)?,
        })),
    }
}
