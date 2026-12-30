use rustc_hir::{
    Expr, ExprKind, LetStmt, LocalSource, Node, PatKind, def::DefKind,
};
use rustc_middle::ty::{self, Ty};
use rustc_span::{Span, Symbol, sym};

use crate::analysis::{Analysis, Body, Mode};
use rustc_span::def_id::LocalDefId;

pub(crate) fn carries(value: Ty<'_>) -> bool {
    let kind = value.kind();
    if let ty::Array(element, _) | ty::Slice(element) | ty::Ref(_, element, _) =
        kind
    {
        return carries(*element);
    }
    if let ty::Tuple(fields) = kind {
        return fields.iter().any(carries);
    }
    if let ty::Adt(def, args) = kind {
        return !def.is_phantom_data() && args.types().any(carries);
    }
    value.is_bool()
}

fn replacement(value: Ty<'_>, purpose: &str) -> String {
    format!(
        "{purpose} stores `{value}` with Boolean data. Store the keys for membership or represent the states with a named enum"
    )
}

fn inputs(value: Ty<'_>) -> usize {
    if let ty::Tuple(fields) = value.peel_refs().kind() {
        return fields.iter().map(inputs).sum::<usize>().max(1);
    }
    1
}

fn signature(analysis: &mut Analysis<'_>, id: LocalDefId) {
    let tcx = analysis.tcx;
    let declaration = tcx.fn_sig(id).instantiate_identity().skip_binder();
    let location = (id, tcx.def_span(id));
    let syntax = tcx.hir_node_by_def_id(id).fn_decl();
    let parameters = declaration.inputs();
    let count = parameters.iter().copied().map(inputs).sum::<usize>();
    let external_method = matches!(
        tcx.impl_of_assoc(id.to_def_id()).and_then(|implementation| tcx.impl_opt_trait_ref(implementation)),
        Some(reference) if analysis.external(reference.instantiate_identity().skip_norm_wip().def_id)
    );
    if count > 6
        && count > parameters.len()
        && !location.1.from_expansion()
        && !external_method
    {
        let signature = syntax
            .and_then(|decl| decl.inputs.last())
            .map_or(location.1, |input| location.1.to(input.span));
        analysis.record((id, signature), "tuple-arguments", format!("this signature takes {count} inputs after expanding tuple parameters. Keep at most six, including the receiver. Move related data and its operations to a named domain type"));
    }
    if tcx.sess.opts.test
        && !location.1.from_expansion()
        && let Some(decl) = syntax
        && let rustc_hir::FnRetTy::Return(output) = decl.output
        && let rustc_hir::TyKind::Path(rustc_hir::QPath::Resolved(_, path)) =
            output.kind
        && let Some(segment) = path.segments.last()
        && let Some(rustc_hir::GenericArg::Type(items)) =
            segment.args().args.first()
        && matches!(items.kind, rustc_hir::TyKind::Tup(_))
        && let Some(body) = tcx.hir_maybe_body_owned_by(id)
        && let checked = tcx.typeck_body(body.id())
        && let tail = body.value.peel_blocks().peel_drop_temps()
        && let value = crate::serialized::success(tcx, checked, tail)
        && value.hir_id != tail.hir_id
        && !value.span.from_expansion()
        && let ExprKind::Tup(fields) = value.kind
        && matches!(fields.len(), 2 | 3)
        && fields.iter().all(|field| {
            matches!(field.kind, ExprKind::Path(ref binding)
                if matches!(checked.qpath_res(binding, field.hir_id),
                    rustc_hir::def::Res::Local(_)))
        })
    {
        for span in [items.span, value.span] {
            let message = "A test helper returns named fixture bindings";
            analysis.record((id, span), "fixture-result", message.into());
        }
    }
    if external_method
        && let Some(decl) = syntax
        && !location.1.from_expansion()
    {
        let output = match decl.output {
            rustc_hir::FnRetTy::Return(ty) => Some(ty),
            rustc_hir::FnRetTy::DefaultReturn(_) => None,
        };
        let positions = decl
            .inputs
            .iter()
            .chain(output)
            .zip(declaration.inputs_and_output);
        for (ty, _) in positions
            .clone()
            .filter(|(_, value)| crate::map_entries::contains_tuple(*value))
        {
            analysis.record(
                (id, ty.span),
                "trait-tuple",
                "The trait specifies this signature".into(),
            );
        }
        for (ty, _) in positions.filter(|(_, value)| value.is_bool()
                || matches!(value.kind(), ty::Ref(_, inner, _) if inner.is_str())) {
            analysis.record((id, ty.span), "trait-scalar", "The library specifies this scalar".into());
        }
    }
    if analysis.mode == Mode::Inventory {
        for input in
            declaration.inputs().iter().filter(|input| carries(**input))
        {
            analysis.record(
                location,
                "inventory-boolean-parameter",
                format!("{input}"),
            );
        }
    }
    let output = declaration.output();
    if !output.is_bool() && carries(output) {
        analysis.record(
            location,
            "bool-storage",
            replacement(output, "this return type"),
        );
    }
}

fn purpose(kind: DefKind) -> Option<&'static str> {
    if kind == DefKind::Field {
        return Some("this field");
    }
    if kind == DefKind::TyAlias {
        return Some("this alias");
    }
    if matches!(kind, DefKind::Static { .. }) {
        return Some("this static");
    }
    None
}

pub(crate) fn declarations(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    for (id, span) in std::mem::take(&mut analysis.collections) {
        if analysis.iterated.get(&id) == Some(&true) {
            analysis.record((id, span), "model-collected-iterator", "Every observed caller iterates this collection. Check whether returning an iterator would change effects or early exits".into());
        }
    }
    for (owner, span, binding) in std::mem::take(&mut analysis.shared) {
        if !matches!(binding, Some(id) if analysis.handoffs.contains(&id)) {
            analysis.record((owner, span), "model-shared-owner", "Check whether this reference-counted value crosses a thread boundary".into());
        }
    }
    let family = |ty: Ty<'_>| {
        let ty::Adt(adt, _) = ty.kind() else {
            return None;
        };
        tcx.get_diagnostic_name(adt.did())
    };
    let ownership = |report: &mut Analysis<'_>, id, value: Ty<'_>| {
        let location = (id, tcx.def_span(id));
        if location.1.from_expansion() {
            return;
        }
        let names = value
            .walk()
            .filter_map(ty::GenericArg::as_type)
            .filter_map(family);
        for name in names {
            match name.as_str() {
                "Rc" | "RcWeak" => report.record(location, "shared-owner", format!("This {name} shares ownership within one thread. Use a borrow or key")),
                "Arc" | "ArcWeak" if report.mode == Mode::Inventory => report.record(location, "model-shared-owner", format!("Check whether this {name} crosses a thread boundary")),
                _ => (),
            }
        }
    };
    for id in tcx.iter_local_def_id().filter(|&id| {
        matches!(tcx.def_kind(id), DefKind::Fn | DefKind::AssocFn)
    }) {
        signature(analysis, id);
        let sig = tcx.fn_sig(id).instantiate_identity().skip_binder();
        for value in sig.inputs_and_output {
            ownership(analysis, id, value);
        }
    }
    for id in tcx.iter_local_def_id() {
        let Some(description) = purpose(tcx.def_kind(id)) else {
            continue;
        };
        let value = tcx.type_of(id).instantiate_identity().skip_norm_wip();
        ownership(analysis, id, value);
        if carries(value) {
            analysis.record(
                (id, tcx.def_span(id)),
                "bool-storage",
                replacement(value, description),
            );
        }
    }
}

fn empty_collection<'tcx>(
    body: &Body<'_, 'tcx>,
    local: &LetStmt<'tcx>,
) -> bool {
    let Some(call) = local.init.and_then(|value| body.call(value)) else {
        return false;
    };
    call.receiver.is_none()
        && call.args.is_empty()
        && [
            sym::BTreeMap,
            sym::HashMap,
            sym::Vec,
            Symbol::intern("BTreeSet"),
            sym::HashSet,
        ]
        .into_iter()
        .any(|family| call.inherent(body.analysis.tcx, family, sym::new))
}

fn discarded_result<'tcx>(
    body: &mut Body<'_, 'tcx>,
    local: &'tcx LetStmt<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if matches!(
        local.source,
        LocalSource::Normal | LocalSource::AssignDesugar
    ) && matches!(local.pat.kind, PatKind::Wild)
        && !local.pat.span.from_expansion()
        && let Some(value) = local.init
        && !value.span.from_expansion()
        && matches!(value.kind, ExprKind::MethodCall(..) | ExprKind::Call(..))
        && let ty::Adt(adt, _) = body.ty(value).kind()
        && tcx.is_diagnostic_item(sym::Result, adt.did())
        && !matches!(body.call(value), Some(call) if tcx.opt_parent(call.def) == tcx.lang_items().result_ok_variant())
    {
        body.record(
            local.pat.span,
            "discarded-result-error",
            "This wildcard discards a Result. Propagate the error with `?` or handle it explicitly before discarding the success value".into(),
        );
    }
}

pub(crate) fn binding<'tcx>(
    body: &mut Body<'_, 'tcx>,
    local: &'tcx LetStmt<'tcx>,
) {
    discarded_result(body, local);
    if body.analysis.mode == Mode::Inventory
        && let PatKind::Binding(_, id, _, None) = local.pat.kind
        && let Some(value) = local.init
    {
        let origin = if let Some(call) = body.call(value)
            && let Some(name) = body.analysis.tcx.opt_item_name(call.def)
            && matches!(name.as_str(), "clone" | "downgrade")
            && let Some(first) = call.first()
        {
            first
        } else {
            value
        };
        if let Some(parent) = body.immutable_local(origin.peel_borrows()) {
            let _ = body.analysis.aliases.insert(id, parent);
        }
    }
    let Some(value) = body.checked.node_type_opt(local.pat.hir_id) else {
        return;
    };
    let PatKind::Binding(mode, ..) = local.pat.kind else {
        return;
    };
    if !carries(value) || empty_collection(body, local) {
        return;
    }
    if value.is_bool() && !mode.1.is_mut() {
        return;
    }
    let purpose = if value.is_bool() {
        "this mutable binding"
    } else {
        "this binding"
    };
    body.record(local.pat.span, "bool-storage", replacement(value, purpose));
}

fn immediate(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    for (_, node) in body.analysis.tcx.hir_parent_iter(expr.hir_id) {
        if matches!(node, Node::Block(_))
            || matches!(node, Node::Expr(expr_node) if matches!(expr_node.kind, ExprKind::Block(..) | ExprKind::DropTemps(_)))
        {
            continue;
        }
        if let Node::Expr(parent) = node {
            return matches!(parent.kind, ExprKind::Match(..));
        }
        return matches!(node, Node::LetStmt(local) if matches!(local.pat.kind, PatKind::Binding(..) | PatKind::Tuple(..)));
    }
    false
}

fn stored(body: &mut Body<'_, '_>, expr: &Expr<'_>, span: Span, purpose: &str) {
    let value = body.ty(expr);
    if carries(value) {
        body.record(span, "bool-storage", replacement(value, purpose));
    }
}

fn closure(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    let ty::Closure(_, args) = body.ty(expr).kind() else {
        return;
    };
    let signature = args.as_closure().sig().skip_binder();
    let input = signature
        .inputs()
        .iter()
        .find(|value| carries(**value))
        .map(|value| (*value, "this closure input"));
    let returned = signature.output();
    let output = if !returned.is_bool() && carries(returned) {
        Some((returned, "this closure output"))
    } else {
        None
    };
    let capture = args
        .as_closure()
        .upvar_tys()
        .iter()
        .find(|value| carries(*value))
        .map(|value| (value, "this closure capture"));
    if let Some((value, purpose)) = input.or(output).or(capture) {
        body.record(expr.span, "bool-storage", replacement(value, purpose));
    }
}

fn collection_write<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    let Some(call) = body.call(expr) else { return };
    let Some(receiver) = call.first() else { return };
    let insert = Symbol::intern("insert");
    let pushes = [
        (sym::BTreeMap, insert),
        (sym::HashMap, insert),
        (sym::Vec, Symbol::intern("push")),
    ];
    if pushes
        .into_iter()
        .any(|(family, name)| call.inherent(body.analysis.tcx, family, name))
    {
        stored(body, receiver, expr.span, "this collection write");
    }
}

fn escapes(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    let Some((_, node)) = body.analysis.tcx.hir_parent_iter(expr.hir_id).next()
    else {
        return false;
    };
    !matches!(node, Node::Expr(parent) if matches!(parent.kind, ExprKind::Call(..) | ExprKind::MethodCall(..)))
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if let ExprKind::Tup(_) = expr.kind
        && let Some(implementation) =
            body.analysis.tcx.impl_of_assoc(body.owner.to_def_id())
        && let Some(reference) =
            body.analysis.tcx.impl_opt_trait_ref(implementation)
        && body
            .analysis
            .external(reference.instantiate_identity().skip_norm_wip().def_id)
        && let result = body
            .analysis
            .tcx
            .hir_body_owned_by(body.owner)
            .value
            .peel_blocks()
        && crate::serialized::success(body.analysis.tcx, body.checked, result)
            .hir_id
            == expr.hir_id
    {
        body.record(
            expr.span,
            "trait-tuple",
            "The trait specifies this result".into(),
        );
    }
    if let ExprKind::Tup([_, _]) = expr.kind
        && !expr.span.from_expansion()
        && let ty::Tuple(fields) = body.ty(expr).kind()
    {
        body.analysis.record_unique(
            (body.owner, expr.span),
            "borrowed-pair",
            if fields.iter().any(Ty::is_ref) {
                Some("This pair borrows a value".into())
            } else {
                None
            },
        );
    }
    if matches!(expr.kind, ExprKind::Array(_) | ExprKind::Repeat(..))
        && !expr.span.from_expansion()
        && !immediate(body, expr)
    {
        stored(body, expr, expr.span, "this array");
    }
    if matches!(expr.kind, ExprKind::Struct(..) | ExprKind::Tup(_))
        && !immediate(body, expr)
        && escapes(body, expr)
    {
        stored(body, expr, expr.span, "this aggregate");
    }
    if let ExprKind::Assign(destination, value, _) = expr.kind
        && matches!(destination.kind, ExprKind::Field(..) | ExprKind::Index(..))
    {
        stored(body, value, expr.span, "this write");
    }
    if matches!(expr.kind, ExprKind::Closure(_)) {
        closure(body, expr);
    }
    let tcx = body.analysis.tcx;
    if let ExprKind::Field(base, field) = expr.kind
        && field
            .name
            .as_str()
            .starts_with(|ch: char| ch.is_ascii_digit())
    {
        let kind = body.ty(base).peel_refs().kind();
        let external = matches!(kind, ty::Adt(def, _) if !def.did().is_local())
            || (matches!(kind, ty::Tuple(_))
                && matches!(body.call(body.initialized(base)), Some(call) if !call.def.is_local()
                && matches!(tcx.crate_name(call.def.krate).as_str(), "core" | "std" | "alloc")));
        body.analysis.record_unique(
            (body.owner, expr.span),
            "external-position",
            if external {
                Some(field.to_string())
            } else {
                None
            },
        );
    }
    if body.analysis.mode == Mode::Inventory
        && let ExprKind::Path(_) = expr.kind
        && let ty::FnDef(def, _) = *body.ty(expr).kind()
        && let Some(id) = def.as_local()
        && !matches!(tcx.parent_hir_node(expr.hir_id), Node::Expr(parent) if matches!(parent.kind, ExprKind::Call(callee, _) if callee.hir_id == expr.hir_id))
    {
        let _ = body.analysis.iterated.insert(id, false);
    }
    collection_write(body, expr);
}
