use rustc_hir::{
    self as hir, Expr, ExprKind, GenericArg, Generics, HirId, Lifetime,
    LifetimeKind, LifetimeSyntax, MatchSource, Mutability, Node, Pat, PatKind,
    Path, QPath, StmtKind, TyKind,
    def::{CtorKind, DefKind, Res},
};
use rustc_middle::ty::{self, TyCtxt};
use rustc_span::{
    Span, Symbol,
    def_id::{DefId, LocalDefId},
    sym,
};

use crate::analysis::Body;

struct CursorLoan {
    field: DefId,
    impl_parameter: Span,
    impl_argument: Span,
    result: Span,
}

fn named_region<'hir>(
    generics: &'hir Generics<'hir>,
) -> Option<&'hir hir::GenericParam<'hir>> {
    let [parameter] = generics.params else {
        return None;
    };
    if !generics.predicates.is_empty()
        || !matches!(
            parameter.kind,
            hir::GenericParamKind::Lifetime {
                kind: hir::LifetimeParamKind::Explicit
            }
        )
        || parameter.span.from_expansion()
    {
        return None;
    }
    Some(parameter)
}

const fn path<'hir, A>(ty: &hir::Ty<'hir, A>) -> Option<&'hir Path<'hir>> {
    let TyKind::Path(QPath::Resolved(None, path)) = ty.kind else {
        return None;
    };
    Some(path)
}

fn written(region: &Lifetime, parameter: LocalDefId) -> Option<Span> {
    let span = region.ident.span;
    if region.kind == LifetimeKind::Param(parameter)
        && region.syntax == LifetimeSyntax::ExplicitBound
        && !span.from_expansion()
    {
        Some(span)
    } else {
        None
    }
}

fn shared_bytes<A>(ty: &hir::Ty<'_, A>, parameter: LocalDefId) -> Option<Span> {
    let TyKind::Ref(region, target, Mutability::Not) = ty.kind else {
        return None;
    };
    let TyKind::Slice(item) = target.kind else {
        return None;
    };
    if !matches!(
        path(item)?.res,
        Res::PrimTy(hir::PrimTy::Uint(ty::UintTy::U8))
    ) {
        return None;
    }
    written(region, parameter)
}

struct CursorImpl {
    parameter: LocalDefId,
    parameter_span: Span,
    argument: Span,
    field: DefId,
}

fn cursor_field(tcx: TyCtxt<'_>, record_id: DefId) -> Option<DefId> {
    let Node::Item(record) = tcx.hir_node_by_def_id(record_id.as_local()?)
    else {
        return None;
    };
    let hir::ItemKind::Struct(_, generics, fields) = record.kind else {
        return None;
    };
    let hir::VariantData::Struct {
        fields: [field], ..
    } = fields
    else {
        return None;
    };
    let declaration = named_region(generics)?;
    let _ = shared_bytes(field.ty, declaration.def_id)?;
    Some(field.def_id.to_def_id())
}

fn cursor_impl(tcx: TyCtxt<'_>, owner: LocalDefId) -> Option<CursorImpl> {
    let impl_id = tcx.impl_of_assoc(owner.to_def_id())?.as_local()?;
    let Node::Item(item) = tcx.hir_node_by_def_id(impl_id) else {
        return None;
    };
    let hir::ItemKind::Impl(implementation) = item.kind else {
        return None;
    };
    if implementation.of_trait.is_some() {
        return None;
    }
    let parameter = named_region(implementation.generics)?;
    let shape = path(implementation.self_ty)?;
    let Res::Def(DefKind::Struct, record) = shape.res else {
        return None;
    };
    let [GenericArg::Lifetime(region)] = shape.segments.last()?.args?.args
    else {
        return None;
    };
    Some(CursorImpl {
        parameter: parameter.def_id,
        parameter_span: parameter.span,
        argument: written(region, parameter.def_id)?,
        field: cursor_field(tcx, record)?,
    })
}

fn method_output<'hir>(
    method: &hir::ImplItem<'hir>,
) -> Option<&'hir hir::Ty<'hir>> {
    let hir::ImplItemKind::Fn(signature, _) = method.kind else {
        return None;
    };
    let [receiver, count] = signature.decl.inputs else {
        return None;
    };
    let TyKind::Ref(reborrow, _, Mutability::Mut) = receiver.kind else {
        return None;
    };
    let [parameter] = method.generics.params else {
        return None;
    };
    if method.span.from_expansion()
        || signature.header.is_unsafe()
        || signature.decl.implicit_self() != hir::ImplicitSelfKind::RefMut
        || reborrow.syntax != LifetimeSyntax::Implicit
        || !parameter.is_elided_lifetime()
        || !method.generics.predicates.is_empty()
        || !matches!(
            path(count)?.res,
            Res::PrimTy(hir::PrimTy::Uint(ty::UintTy::Usize))
        )
    {
        return None;
    }
    let hir::FnRetTy::Return(result) = signature.decl.output else {
        return None;
    };
    Some(result)
}

fn loan_result(
    tcx: TyCtxt<'_>,
    output: &hir::Ty<'_>,
    parameter: LocalDefId,
) -> Option<Span> {
    let result = path(output)?;
    let Res::Def(DefKind::Enum, result_id) = result.res else {
        return None;
    };
    let [GenericArg::Type(value), GenericArg::Type(error_type)] =
        result.segments.last()?.args?.args
    else {
        return None;
    };
    let error = path(error_type)?;
    if !tcx.is_diagnostic_item(sym::Result, result_id)
        || !matches!(error.res, Res::Def(DefKind::Struct | DefKind::Enum, _))
        || error.segments.last()?.args.is_some()
    {
        return None;
    }
    shared_bytes(value, parameter)
}

fn receiver_loan(tcx: TyCtxt<'_>, owner: LocalDefId) -> Option<CursorLoan> {
    let Node::ImplItem(method) = tcx.hir_node_by_def_id(owner) else {
        return None;
    };
    let result = method_output(method)?;
    let implementation = cursor_impl(tcx, owner)?;
    Some(CursorLoan {
        field: implementation.field,
        impl_parameter: implementation.parameter_span,
        impl_argument: implementation.argument,
        result: loan_result(tcx, result, implementation.parameter)?,
    })
}

fn binding(pattern: &Pat<'_>) -> Option<HirId> {
    let PatKind::Binding(hir::BindingMode::NONE, id, _, None) = pattern.kind
    else {
        return None;
    };
    if pattern.span.from_expansion() {
        None
    } else {
        Some(id)
    }
}

fn is_local(body: &Body<'_, '_>, value: &Expr<'_>, id: HirId) -> bool {
    matches!(value.kind, ExprKind::Path(ref path)
        if body.checked.qpath_res(path, value.hir_id) == Res::Local(id))
        && !value.span.from_expansion()
}

fn is_cursor_field(
    body: &Body<'_, '_>,
    value: &Expr<'_>,
    receiver: HirId,
    field: DefId,
) -> bool {
    let ExprKind::Field(base, _) = value.kind else {
        return false;
    };
    let ty::Adt(record, _) = body.checked.expr_ty_adjusted(base).kind() else {
        return false;
    };
    if !record.is_struct()
        || !is_local(body, base, receiver)
        || value.span.from_expansion()
    {
        return false;
    }
    let member = body
        .checked
        .opt_field_index(value.hir_id)
        .and_then(|index| record.non_enum_variant().fields.get(index));
    matches!(member, Some(resolved) if resolved.did == field)
}

fn is_slice_split(tcx: TyCtxt<'_>, def: DefId) -> bool {
    if def.is_local()
        || tcx.crate_name(def.krate) != sym::core
        || tcx.item_name(def) != Symbol::intern("split_at_checked")
    {
        return false;
    }
    let Some(owner) = tcx.impl_of_assoc(def) else {
        return false;
    };
    tcx.impl_opt_trait_ref(owner).is_none()
        && matches!(
            tcx.type_of(owner)
                .instantiate_identity()
                .skip_norm_wip()
                .kind(),
            ty::Slice(_)
        )
}

struct Inputs {
    receiver: HirId,
    count: HirId,
}

fn split_cursor<'tcx>(
    body: &Body<'_, 'tcx>,
    init: &'tcx Expr<'tcx>,
    inputs: &Inputs,
    field: DefId,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let ExprKind::Match(branch, _, MatchSource::TryDesugar(_)) = init.kind
    else {
        return None;
    };
    let ExprKind::Call(_, [converted]) = branch.kind else {
        return None;
    };
    let convert = body.call(converted)?;
    let (Some(split), [error]) = (convert.receiver, convert.args) else {
        return None;
    };
    let ExprKind::Path(ref path) = error.kind else {
        return None;
    };
    if !convert.inherent(tcx, sym::Option, Symbol::intern("ok_or"))
        || !matches!(
            body.checked.qpath_res(path, error.hir_id),
            Res::Def(DefKind::Ctor(_, CtorKind::Const), _)
        )
        || error.span.from_expansion()
        || split.span.from_expansion()
        || converted.span.from_expansion()
    {
        return None;
    }
    let call = body.call(split)?;
    let (Some(source), [size]) = (call.receiver, call.args) else {
        return None;
    };
    if is_slice_split(tcx, call.def)
        && is_cursor_field(body, source, inputs.receiver, field)
        && is_local(body, size, inputs.count)
    {
        Some(())
    } else {
        None
    }
}

fn advances(body: &Body<'_, '_>, field: DefId) -> Option<()> {
    let tcx = body.analysis.tcx;
    let function = tcx.hir_body_owned_by(body.owner);
    let [receiver, count] = function.params else {
        return None;
    };
    let inputs = Inputs {
        receiver: binding(receiver.pat)?,
        count: binding(count.pat)?,
    };
    let ExprKind::Block(block, None) = function.value.kind else {
        return None;
    };
    let [first, second] = block.stmts else {
        return None;
    };
    let (StmtKind::Let(capture), StmtKind::Semi(update)) =
        (first.kind, second.kind)
    else {
        return None;
    };
    let PatKind::Tuple([head, tail], rest) = capture.pat.kind else {
        return None;
    };
    let ExprKind::Assign(place, value, _) = update.kind else {
        return None;
    };
    split_cursor(body, capture.init?, &inputs, field)?;
    if rest.as_opt_usize().is_some()
        || capture.ty.is_some()
        || capture.els.is_some()
        || !is_cursor_field(body, place, inputs.receiver, field)
        || !is_local(body, value, binding(tail)?)
        || update.span.from_expansion()
    {
        return None;
    }
    successful_head(body, block.expr?, binding(head)?)
}

fn successful_head<'tcx>(
    body: &Body<'_, 'tcx>,
    result: &'tcx Expr<'tcx>,
    head: HirId,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let call = body.call(result)?;
    let (None, [value]) = (call.receiver, call.args) else {
        return None;
    };
    let variant = tcx.opt_parent(call.def)?;
    if !result.span.from_expansion()
        && tcx.item_name(variant) == sym::Ok
        && tcx.is_diagnostic_item(sym::Result, tcx.opt_parent(variant)?)
        && is_local(body, value, head)
    {
        Some(())
    } else {
        None
    }
}

pub(crate) fn method(body: &mut Body<'_, '_>) {
    let Some(loan) = receiver_loan(body.analysis.tcx, body.owner) else {
        return;
    };
    if advances(body, loan.field).is_none() {
        return;
    }
    for (span, rule) in [
        (loan.impl_parameter, "cursor-impl-parameter"),
        (loan.impl_argument, "cursor-impl-argument"),
        (loan.result, "cursor-result-loan"),
    ] {
        body.record(span, rule, "Named loan of immutable cursor input".into());
    }
}
