use std::collections::{HashMap, HashSet};

use rustc_hir::{
    Expr, ExprKind, HirId, Node, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty};
use rustc_span::{
    Span, Symbol,
    def_id::{DefId, LocalDefId},
    sym,
};

use crate::analysis::{Analysis, Body, Call};

#[derive(Eq, Hash, PartialEq)]
struct Use<'tcx> {
    state: Ty<'tcx>,
    path: Vec<DefId>,
    configuration: Ty<'tcx>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Source {
    Fixed,
    Supplied,
}

struct Argument {
    owner: LocalDefId,
    span: Span,
    source: Source,
    operation: Symbol,
}

#[derive(Default)]
pub(crate) struct Uses<'tcx> {
    arguments: HashMap<Use<'tcx>, Vec<Argument>>,
    replaced: HashSet<HirId>,
}

pub(crate) fn assignment(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    if let ExprKind::Assign(place, _, _) = expr.kind
        && let Some(id) = binding(body, place)
    {
        let _ = body.analysis.configurations.replaced.insert(id);
    }
}

fn binding(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<HirId> {
    let ExprKind::Path(ref path) = expr.kind else {
        return None;
    };
    let Res::Local(id) = body.checked.qpath_res(path, expr.hir_id) else {
        return None;
    };
    Some(id)
}

fn field<'tcx>(
    body: &Body<'_, 'tcx>,
    record: Ty<'tcx>,
    id: HirId,
) -> Option<DefId> {
    let ty::Adt(adt, _) = record.peel_refs().kind() else {
        return None;
    };
    if !adt.is_struct() {
        return None;
    }
    Some(
        adt.non_enum_variant()
            .fields
            .get(body.checked.opt_field_index(id)?)?
            .did,
    )
}

fn destructured<'tcx>(
    body: &Body<'_, 'tcx>,
    id: HirId,
) -> Option<(&'tcx Expr<'tcx>, DefId)> {
    let mut parents = body.analysis.tcx.hir_parent_iter(id);
    let (_, Node::PatField(member)) = parents.next()? else {
        return None;
    };
    let (_, Node::Pat(record)) = parents.next()? else {
        return None;
    };
    let (_, Node::LetStmt(local)) = parents.next()? else {
        return None;
    };
    let definition = field(body, body.checked.pat_ty(record), member.hir_id)?;
    Some((local.init?, definition))
}

fn cloned_receiver<'tcx>(
    body: &Body<'_, 'tcx>,
    id: HirId,
    root: HirId,
) -> Option<&'tcx Expr<'tcx>> {
    let tcx = body.analysis.tcx;
    let Node::LetStmt(local) = tcx.hir_parent_iter(id).next()?.1 else {
        return None;
    };
    let init = local.init?;
    if init.span.from_expansion() {
        return None;
    }
    let call = body.call(init)?;
    let receiver = call.receiver?;
    if tcx.is_diagnostic_item(sym::Clone, tcx.trait_of_assoc(call.def)?)
        && tcx.item_name(call.def) == sym::clone
        && binding(body, receiver) == Some(root)
        && body.ty(receiver).peel_refs() == body.ty(init).peel_refs()
    {
        return Some(receiver);
    }
    None
}

fn projected<'tcx>(
    body: &Body<'_, 'tcx>,
    base: &'tcx Expr<'tcx>,
    id: HirId,
) -> Option<DefId> {
    if body.ty(base).peel_refs()
        != body.checked.expr_ty_adjusted(base).peel_refs()
    {
        return None;
    }
    field(body, body.ty(base), id)
}

fn receiver<'tcx>(
    body: &Body<'_, 'tcx>,
    input: &'tcx Expr<'tcx>,
) -> Option<Vec<DefId>> {
    let tcx = body.analysis.tcx;
    let first = tcx.hir_body_owned_by(body.owner).params.first()?;
    let PatKind::Binding(_, root, ident, None) = first.pat.kind else {
        return None;
    };
    if ident.name != rustc_span::kw::SelfLower {
        return None;
    }
    let mut path = Vec::new();
    let mut value = input;
    loop {
        let current = value.peel_borrows();
        if current.span.from_expansion() {
            return None;
        }
        if let ExprKind::Field(base, _) = current.kind {
            path.push(projected(body, base, current.hir_id)?);
            value = base;
            continue;
        }
        let local = binding(body, current)?;
        if local == root {
            break;
        }
        if body.analysis.configurations.replaced.contains(&local) {
            return None;
        }
        if let Some((init, member)) = destructured(body, local) {
            path.push(member);
            value = init;
            continue;
        }
        if let Some(origin) = cloned_receiver(body, local, root) {
            value = origin;
            continue;
        }
        let init = body.initialized(current);
        if init.hir_id == current.hir_id {
            return None;
        }
        value = init;
    }
    if path.is_empty() {
        return None;
    }
    path.reverse();
    Some(path)
}

fn source<'tcx>(
    body: &Body<'_, 'tcx>,
    arg: &'tcx Expr<'tcx>,
) -> Option<Source> {
    let tcx = body.analysis.tcx;
    let mut value = body.initialized(arg.peel_borrows());
    if value.span.from_expansion() {
        return None;
    }
    if let Some(call) = body.call(value)
        && tcx.is_diagnostic_item(sym::Default, tcx.trait_of_assoc(call.def)?)
        && tcx.item_name(call.def).as_str() == "default"
    {
        return Some(Source::Fixed);
    }
    if let ExprKind::Path(ref path) = value.kind
        && matches!(
            body.checked.qpath_res(path, value.hir_id),
            Res::Def(DefKind::AssocConst, _)
        )
    {
        return Some(Source::Fixed);
    }
    while let ExprKind::Field(base, _) = value.kind {
        if body.ty(base).peel_refs()
            != body.checked.expr_ty_adjusted(base).peel_refs()
        {
            return None;
        }
        value = base;
    }
    let id = body.immutable_local(value)?;
    let (_, parent) = tcx.hir_parent_iter(id).find(|(_, node)| {
        !matches!(node, Node::Pat(..) | Node::PatField(..))
    })?;
    if let Node::Param(parameter) = parent
        && tcx.hir_body_owned_by(body.owner).params.first()?.hir_id
            != parameter.hir_id
    {
        return Some(Source::Supplied);
    }
    None
}

struct Operation<'tcx> {
    state: Ty<'tcx>,
    path: Vec<DefId>,
    name: Symbol,
}

fn observe<'tcx>(
    body: &mut Body<'_, 'tcx>,
    operation: &Operation<'tcx>,
    value: &'tcx Expr<'tcx>,
) {
    let configuration = body.ty(value).peel_refs();
    let ty::Adt(adt, args) = configuration.kind() else {
        return;
    };
    if !args.is_empty()
        || !adt.is_struct()
        || adt.non_enum_variant().ctor.is_some()
        || adt.non_enum_variant().fields.is_empty()
    {
        return;
    }
    let Some(source) = source(body, value) else {
        return;
    };
    let key = Use {
        state: operation.state,
        path: operation.path.clone(),
        configuration,
    };
    body.analysis
        .configurations
        .arguments
        .entry(key)
        .or_default()
        .push(Argument {
            owner: body.owner,
            span: value.span,
            source,
            operation: operation.name,
        });
}

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if expr.span.from_expansion()
        || call.args.is_empty()
        || !matches!(tcx.def_kind(body.owner), DefKind::AssocFn)
        || !matches!(tcx.def_kind(call.def), DefKind::Fn | DefKind::AssocFn)
    {
        return;
    }
    let mut inputs = call.receiver.into_iter().chain(call.args.iter());
    let Some(input) = inputs.next() else { return };
    let Some(path) = receiver(body, input) else {
        return;
    };
    let operation = Operation {
        state: body.ty(input).peel_refs(),
        path,
        name: tcx.item_name(call.def),
    };
    for value in inputs {
        observe(body, &operation, value);
        let ExprKind::Struct(_, fields, _) = value.kind else {
            continue;
        };
        for member in fields {
            observe(body, &operation, member.expr);
        }
    }
}

fn compare<'tcx>(
    analysis: &mut Analysis<'tcx>,
    usage: &Use<'tcx>,
    arguments: &[Argument],
) {
    let path = usage
        .path
        .iter()
        .map(|id| analysis.tcx.item_name(*id).to_string())
        .collect::<Vec<_>>()
        .join(".");
    for argument in arguments {
        let Some(other) = arguments.iter().find(|other| {
            other.source != argument.source && argument.owner != other.owner
        }) else {
            continue;
        };
        let (fixed, supplied) = match argument.source {
            Source::Fixed => (argument.operation, other.operation),
            Source::Supplied => (other.operation, argument.operation),
        };
        analysis.record((argument.owner, argument.span), "model-configuration-source", format!("For `self.{path}`, `{fixed}` uses a fixed `{}` and `{supplied}` takes it from the caller. Check admission, restore and the next operation with a different configuration", usage.configuration));
    }
}

pub(crate) fn finish(analysis: &mut Analysis<'_>) {
    for (usage, arguments) in
        std::mem::take(&mut analysis.configurations.arguments)
    {
        compare(analysis, &usage, &arguments);
    }
}
