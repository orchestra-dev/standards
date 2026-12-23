use std::{
    collections::{BTreeSet, HashSet},
    ops::ControlFlow,
};

use rustc_ast::{LitFloatType, LitIntType, LitKind};
use rustc_hir::{
    BodyId, Expr, ExprKind, GenericArg, HirId, LetStmt, Node, PathSegment,
    QPath,
    def::{CtorKind, DefKind, Res},
    intravisit::{self, InferKind, Visitor},
};
use rustc_middle::ty::{
    self, Ty, TyCtxt, TypeSuperVisitable, TypeVisitable, TypeVisitor,
    TypeckResults,
};
use rustc_span::{Span, def_id::DefId, kw};

use crate::analysis::Body;

pub(super) fn is_anchored<'tcx>(
    body: &Body<'_, 'tcx>,
    receiver: &'tcx Expr<'tcx>,
) -> bool {
    Producer {
        tcx: body.analysis.tcx,
        checked: body.checked,
        bindings: HashSet::new(),
        callbacks: HashSet::new(),
        remaining: 512,
    }
    .visit_expr(receiver)
    .is_continue()
}

#[derive(Default)]
enum Direction {
    Input,
    #[default]
    Output,
}

#[derive(Default)]
struct Parameters {
    indices: BTreeSet<u32>,
    direction: Direction,
}

impl<'tcx> TypeVisitor<TyCtxt<'tcx>> for Parameters {
    fn visit_ty(&mut self, value: Ty<'tcx>) {
        if let ty::Param(parameter) = value.kind() {
            let _ = self.indices.insert(parameter.index);
        }
        if !(matches!(self.direction, Direction::Input)
            && matches!(
                value.kind(),
                ty::Alias(..) | ty::FnPtr(..) | ty::Dynamic(..)
            ))
        {
            value.super_visit_with(self);
        }
    }

    fn visit_const(&mut self, value: ty::Const<'tcx>) {
        if let ty::ConstKind::Param(parameter) = value.kind() {
            let _ = self.indices.insert(parameter.index);
        }
        if matches!(self.direction, Direction::Output) {
            value.super_visit_with(self);
        }
    }
}

struct Omitted;

impl<'tcx> Visitor<'tcx> for Omitted {
    type Result = ControlFlow<()>;

    fn visit_infer(
        &mut self,
        _: HirId,
        _: Span,
        _: InferKind<'tcx>,
    ) -> Self::Result {
        ControlFlow::Break(())
    }

    fn visit_path_segment(
        &mut self,
        segment: &'tcx PathSegment<'tcx>,
    ) -> Self::Result {
        if segment.infer_args
            && matches!(
                segment.res,
                Res::Def(DefKind::Struct | DefKind::Enum | DefKind::TyAlias, _)
            )
            && segment.args.is_none()
        {
            return ControlFlow::Break(());
        }
        intravisit::walk_path_segment(self, segment)
    }
}

pub(super) struct Path<'tcx> {
    pub(super) last: &'tcx PathSegment<'tcx>,
    preceding: &'tcx [PathSegment<'tcx>],
    self_type: Option<&'tcx rustc_hir::Ty<'tcx>>,
}

impl<'tcx> Path<'tcx> {
    pub(super) fn of(written: QPath<'tcx>) -> Option<Self> {
        match written {
            QPath::Resolved(self_type, path) => {
                let (last, preceding) = path.segments.split_last()?;
                Some(Self {
                    last,
                    preceding,
                    self_type,
                })
            }
            QPath::TypeRelative(self_type, last) => Some(Self {
                last,
                preceding: &[],
                self_type: Some(self_type),
            }),
        }
    }

    fn written(&self, tcx: TyCtxt<'_>, owner: DefId, index: usize) -> bool {
        let generics = tcx.generics_of(owner);
        let param = generics.param_at(index, tcx);
        if param.name == kw::SelfUpper {
            return matches!(self.self_type, Some(ty) if Omitted.visit_ty_unambig(ty).is_continue());
        }
        let scope = tcx.parent(param.def_id);
        let declared = if scope == owner
            || tcx.res_generics_def_id(self.last.res) == Some(scope)
        {
            Some(self.last)
        } else {
            self.preceding
                .iter()
                .rev()
                .find(|segment| segment.res.opt_def_id() == Some(scope))
        };
        matches!(declared, Some(segment) if explicit_argument(tcx.generics_of(scope), index, segment))
    }
}

fn explicit_argument(
    generics: &ty::Generics,
    index: usize,
    segment: &PathSegment<'_>,
) -> bool {
    let mut parameters = generics.own_params.iter().filter(|param| {
        !matches!(param.kind, ty::GenericParamDefKind::Lifetime)
            && param.name != kw::SelfUpper
    });
    let Some(position) =
        parameters.position(|param| param.index as usize == index)
    else {
        return false;
    };
    let argument = segment
        .args()
        .args
        .iter()
        .filter(|arg| !matches!(arg, GenericArg::Lifetime(_)))
        .nth(position);
    matches!(argument, Some(arg) if Omitted.visit_generic_arg(arg).is_continue())
}

struct Producer<'tcx> {
    tcx: TyCtxt<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
    bindings: HashSet<HirId>,
    callbacks: HashSet<BodyId>,
    remaining: usize,
}

impl<'tcx> Producer<'tcx> {
    fn has_unfixed_output(&self, id: DefId, path: &Path<'tcx>) -> bool {
        let tcx = self.tcx;
        if tcx.generics_of(id).count() == 0 {
            return false;
        }
        let signature = tcx.fn_sig(id).instantiate_identity().skip_binder();
        let mut inputs = Parameters {
            direction: Direction::Input,
            ..Parameters::default()
        };
        for input in signature.inputs() {
            input.visit_with(&mut inputs);
        }
        let mut output = Parameters::default();
        signature.output().visit_with(&mut output);
        output.indices.difference(&inputs.indices).any(|&index| !matches!(usize::try_from(index), Ok(position) if path.written(tcx, id, position)))
    }

    fn name(
        &mut self,
        expr: &'tcx Expr<'tcx>,
        syntax: QPath<'tcx>,
    ) -> ControlFlow<()> {
        let tcx = self.tcx;
        let checked = self.checked;
        let resolution = checked.qpath_res(&syntax, expr.hir_id);
        if let Res::Local(id) = resolution {
            return self.binding(id);
        }
        let Some(path) = Path::of(syntax) else {
            return ControlFlow::Break(());
        };
        if let Res::Def(DefKind::Ctor(_, CtorKind::Const), id) = resolution {
            return Self::type_arguments(tcx, id, &path);
        }
        if let Some(ty::FnDef(id, _)) = checked.expr_ty_opt(expr).map(Ty::kind)
            && self.has_unfixed_output(*id, &path)
        {
            return ControlFlow::Break(());
        }
        ControlFlow::Continue(())
    }

    fn type_arguments(
        tcx: TyCtxt<'tcx>,
        id: DefId,
        path: &Path<'tcx>,
    ) -> ControlFlow<()> {
        let params = tcx.generics_of(id);
        let unwritten = (0..params.count()).any(|position| {
            !matches!(
                params.param_at(position, tcx).kind,
                ty::GenericParamDefKind::Lifetime
            ) && !path.written(tcx, id, position)
        });
        if unwritten {
            ControlFlow::Break(())
        } else {
            ControlFlow::Continue(())
        }
    }

    fn binding(&mut self, id: HirId) -> ControlFlow<()> {
        let tcx = self.tcx;
        let mut parents = tcx.hir_parent_iter(id);
        let owner = parents.find(|(_, node)| {
            !matches!(node, Node::Pat(_) | Node::PatField(_))
        });
        if let Some((_, Node::LetStmt(local))) = owner {
            return self.initializer(id, local);
        }
        if let Some((_, Node::Param(param))) = owner {
            return self
                .parameter(param.hir_id, parents.next().map(|(_, node)| node));
        }
        ControlFlow::Break(())
    }

    fn initializer(
        &mut self,
        id: HirId,
        local: &'tcx LetStmt<'tcx>,
    ) -> ControlFlow<()> {
        if matches!(local.ty, Some(ty) if Omitted.visit_ty_unambig(ty).is_continue())
            || !self.bindings.insert(id)
        {
            return ControlFlow::Continue(());
        }
        let Node::Pat(pat) = self.tcx.hir_node(id) else {
            return ControlFlow::Break(());
        };
        if let rustc_hir::PatKind::Binding(mode, _, _, _) = pat.kind
            && !mode.1.is_mut()
            && let Some(init) = local.init
        {
            return self.visit_expr(init);
        }
        ControlFlow::Break(())
    }

    fn parameter(
        &self,
        id: HirId,
        parent: Option<Node<'tcx>>,
    ) -> ControlFlow<()> {
        let Some(Node::Expr(Expr {
            kind: ExprKind::Closure(closure),
            ..
        })) = parent
        else {
            return ControlFlow::Continue(());
        };
        if self.callbacks.contains(&closure.body) {
            return ControlFlow::Continue(());
        }
        let body = self.tcx.hir_body(closure.body);
        let explicit = body.params.iter().zip(closure.fn_decl.inputs).any(
            |(param, ty)| {
                param.hir_id == id && Omitted.visit_ty_unambig(ty).is_continue()
            },
        );
        if explicit {
            ControlFlow::Continue(())
        } else {
            ControlFlow::Break(())
        }
    }

    fn structure(
        &self,
        expr: &'tcx Expr<'tcx>,
        syntax: QPath<'tcx>,
    ) -> ControlFlow<()> {
        let tcx = self.tcx;
        let resolution = self.checked.qpath_res(&syntax, expr.hir_id);
        let Some(def) = tcx.res_generics_def_id(resolution) else {
            return ControlFlow::Break(());
        };
        let Some(path) = Path::of(syntax) else {
            return ControlFlow::Break(());
        };
        Self::type_arguments(tcx, def, &path)
    }

    fn method(
        &self,
        expr: &'tcx Expr<'tcx>,
        segment: &'tcx PathSegment<'tcx>,
    ) -> ControlFlow<()> {
        let Some(id) = self.checked.type_dependent_def_id(expr.hir_id) else {
            return ControlFlow::Break(());
        };
        let path = Path {
            last: segment,
            preceding: &[],
            self_type: None,
        };
        if self.has_unfixed_output(id, &path) {
            return ControlFlow::Break(());
        }
        ControlFlow::Continue(())
    }
}

impl<'tcx> Visitor<'tcx> for Producer<'tcx> {
    type Result = ControlFlow<()>;

    fn visit_nested_body(&mut self, id: BodyId) -> Self::Result {
        let owner = self.tcx.hir_body_owner_def_id(id);
        if !self.tcx.has_typeck_results(owner) {
            return ControlFlow::Break(());
        }
        let outer = self.checked;
        self.checked = self.tcx.typeck_body(id);
        let _ = self.callbacks.insert(id);
        let result = self.visit_body(self.tcx.hir_body(id));
        let _ = self.callbacks.remove(&id);
        self.checked = outer;
        result
    }

    fn visit_generic_arg(&mut self, _: &'tcx GenericArg<'tcx>) -> Self::Result {
        ControlFlow::Continue(())
    }

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) -> Self::Result {
        if self.remaining == 0
            || expr.span.from_expansion()
            || expr.hir_id.owner != self.checked.hir_owner
        {
            return ControlFlow::Break(());
        }
        self.remaining -= 1;
        if let ExprKind::MethodCall(segment, ..) = expr.kind {
            self.method(expr, segment)?;
        }
        if let ExprKind::Path(path) = expr.kind {
            self.name(expr, path)?;
        }
        if let ExprKind::Struct(path, ..) = expr.kind {
            self.structure(expr, *path)?;
        }
        if expr_is_unanchored(self.checked, expr) {
            return ControlFlow::Break(());
        }
        intravisit::walk_expr(self, expr)
    }
}

fn expr_is_unanchored(checked: &TypeckResults<'_>, expr: &Expr<'_>) -> bool {
    matches!(expr.kind, ExprKind::Array([]))
        || matches!(
            expr.kind,
            ExprKind::Lit(literal) if matches!(literal.node, LitKind::Int(.., LitIntType::Unsuffixed) | LitKind::Float(.., LitFloatType::Unsuffixed))
        ) && !matches!(
            checked.expr_ty_opt(expr).map(Ty::kind),
            Some(ty::Int(ty::IntTy::I32) | ty::Float(ty::FloatTy::F64))
        )
}
