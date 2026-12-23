use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty;
use rustc_span::{
    Symbol,
    hygiene::{ExpnKind, MacroKind},
    sym,
};

use crate::analysis::{Body, Call};

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    comparison(body, expr, call);
    crate::traits::arithmetic_call(body, expr, call);
    crate::sequences::pairing(body, expr, call);
    crate::admission::operation(body, expr, call);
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

fn comparison(body: &mut Body<'_, '_>, expr: &Expr<'_>, call: &Call<'_>) {
    let tcx = body.analysis.tcx;
    if expr.span.from_expansion() {
        return;
    }
    let Some(name) = tcx.opt_item_name(call.def) else {
        return;
    };
    let operation = name.as_str();
    if !matches!(
        operation.strip_prefix("is_").unwrap_or(operation),
        "eq" | "ne" | "lt" | "le" | "gt" | "ge"
    ) {
        return;
    }
    let rule = if call.receiver.is_some()
        && let Some(owner) = tcx.trait_of_assoc(call.def)
        && tcx.is_diagnostic_item(sym::Iterator, owner)
    {
        "iterator-comparison"
    } else {
        "other-comparison"
    };
    body.record(expr.span, rule, operation.into());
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
