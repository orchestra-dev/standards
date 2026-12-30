use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty;
use rustc_span::{
    Symbol,
    hygiene::{ExpnKind, MacroKind},
    sym,
};

use crate::analysis::{Body, Call};

fn library_inputs<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if !body.analysis.external(call.def)
        || !matches!(
            tcx.def_kind(call.def),
            rustc_hir::def::DefKind::Fn | rustc_hir::def::DefKind::AssocFn
        )
        || expr.span.from_expansion()
    {
        return;
    }
    let signature = tcx.fn_sig(call.def).instantiate_identity().skip_binder();
    let inputs = signature
        .inputs()
        .iter()
        .skip(usize::from(call.receiver.is_some()));
    for (arg, ty) in call.args.iter().zip(inputs) {
        if matches!(arg.kind, ExprKind::Tup(_))
            && matches!(
                tcx.crate_name(call.def.krate).as_str(),
                "nom" | "winnow"
            )
            && tcx.item_name(call.def).as_str() == "alt"
        {
            body.record(
                arg.span,
                "trait-tuple",
                "The parser combines these alternatives".into(),
            );
        }
        if ty.is_bool() && matches!(arg.kind, ExprKind::Lit(_)) {
            body.record(
                arg.span,
                "api-boolean",
                "The library parameter requires a Boolean".into(),
            );
        }
    }
}

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    library_inputs(body, expr, call);
    if !expr.span.from_expansion()
        && let ty::Adt(adt, _) = body.ty(expr).kind()
        && let Some(kind) = tcx.get_diagnostic_name(adt.did())
        && let Some(name) = tcx.opt_item_name(call.def)
        && matches!(
            name.as_str(),
            "new"
                | "new_cyclic"
                | "from"
                | "default"
                | "clone"
                | "downgrade"
                | "new_uninit"
                | "new_uninit_slice"
        )
    {
        if matches!(kind.as_str(), "Rc" | "RcWeak") {
            body.record(expr.span, "shared-owner", format!("This {kind} shares ownership within one thread. Use a borrow or key"));
        }
        let binding = if let rustc_hir::Node::LetStmt(local) =
            tcx.parent_hir_node(expr.hir_id)
        {
            Some(local.pat.hir_id)
        } else {
            None
        };
        if matches!(kind.as_str(), "Arc" | "ArcWeak")
            && body.analysis.mode == crate::analysis::Mode::Inventory
        {
            body.analysis.shared.push((body.owner, expr.span, binding));
        }
    }
    let closure_captures = |arg| {
        let ExprKind::Closure(closure) = body.initialized(arg).kind else {
            return None;
        };
        Some(tcx.closure_captures(closure.def_id))
    };
    if body.analysis.mode == crate::analysis::Mode::Inventory
        && !call.def.is_local()
        && let Some(name) = tcx.opt_item_name(call.def)
        && matches!(
            name.as_str(),
            "spawn"
                | "spawn_fifo"
                | "join"
                | "scope"
                | "install"
                | "broadcast"
                | "for_each"
        )
        && (matches!(
            tcx.crate_name(call.def.krate).as_str(),
            "rayon" | "rayon_core"
        ) || (name.as_str() == "spawn"
            && tcx.def_path_str(call.def).starts_with("std::thread::")))
    {
        let captures = call
            .args
            .iter()
            .filter_map(closure_captures)
            .flatten()
            .map(|capture| capture.get_root_variable())
            .collect::<Vec<_>>();
        let parent =
            |id: &rustc_hir::HirId| body.analysis.aliases.get(id).copied();
        for root in captures {
            let sources = std::iter::successors(Some(root), parent);
            body.analysis.handoffs.extend(sources);
        }
    }
    crate::traits::arithmetic_call(body, expr, call);
    crate::sequences::pairing(body, expr, call);
    crate::admission::operation(body, expr, call);
    crate::iteration::inspect(body, expr, call);
    crate::previous_field::inspect(body, expr, call);
    crate::wire::checked_lengths(body, expr, call);
    crate::wire::fixture(body, expr, call);
    crate::wire::encoder(body, expr, call);
    if boolean_wire(body, expr, call) {
        body.record(expr.span, "serde-bool-codec", "this Serde codec reads or writes a Boolean choice. Derive a wire enum with named cases and update its readers and fixtures".into());
    }
    for argument in call.args {
        if let ty::FnDef(id, _) = body.ty(argument).kind()
            && tcx.is_diagnostic_item(sym::mem_drop, *id)
        {
            body.record(argument.span, "drop-fn", "pass a callback that explicitly discards the value with `let _ = value;` or bind the successful value with `let _ = operation()?;`".into());
        }
    }
    let default = Symbol::intern("unwrap_or_default");
    let result = call.inherent(tcx, sym::Result, default);
    let option = call.inherent(tcx, sym::Option, default)
        && matches!(call.first().and_then(|value| body.call(body.initialized(value))),
            Some(inner) if inner.inherent(tcx, sym::Result, Symbol::intern("ok")));
    if result || option {
        body.record(expr.span, "discarded-result-error", "this default discards a Result error. Propagate it with `?` or handle `Err(error)` explicitly and return a named failure".into());
    }
}

fn boolean_wire(body: &Body<'_, '_>, expr: &Expr<'_>, call: &Call<'_>) -> bool {
    let tcx = body.analysis.tcx;
    let Some(id) = tcx.trait_of_assoc(call.def) else {
        return false;
    };
    if id.is_local()
        || !matches!(tcx.crate_name(id.krate).as_str(), "serde_core" | "serde")
    {
        return false;
    }
    if expr.span.macro_backtrace().any(|expansion| {
        matches!(expansion.kind, ExpnKind::Macro(MacroKind::Derive, _))
    }) {
        return false;
    }
    match (tcx.item_name(id).as_str(), tcx.item_name(call.def).as_str()) {
        ("Serializer", "serialize_bool")
        | ("Deserializer", "deserialize_bool") => true,
        ("Serialize", "serialize") | ("Deserialize", "deserialize") => {
            boolean_argument(body, expr)
        }
        _ => false,
    }
}

fn boolean_argument(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    let arguments = if let ExprKind::Call(callee, _) = expr.kind {
        let ty::FnDef(_, args) = body.ty(callee).kind() else {
            return false;
        };
        args.skip_binder()
    } else {
        body.checked.node_args(expr.hir_id)
    };
    matches!(arguments.types().next(), Some(value) if crate::storage::carries(value))
}
