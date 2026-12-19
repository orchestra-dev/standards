use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty;
use rustc_span::{Symbol, hygiene::{ExpnKind, MacroKind}, sym};

use crate::analysis::{Body, Call};

pub fn inspect<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>, call: &Call<'tcx>) {
    let tcx = body.analysis.tcx;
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
    let result = body.inherent(call, sym::Result, default);
    let option = body.inherent(call, sym::Option, default)
        && call.first().is_some_and(|option| {
            body.call(body.initialized(option))
                .is_some_and(|inner| body.inherent(&inner, sym::Result, Symbol::intern("ok")))
        });
    if result || option {
        body.record(expr.span, "discarded-result-error", "this default discards a Result error. Propagate it with `?` or handle `Err(error)` explicitly and return a named failure".into());
    }
}

fn boolean_wire(body: &Body<'_, '_>, expr: &Expr<'_>, call: &Call<'_>) -> bool {
    let tcx = body.analysis.tcx;
    let Some(id) = tcx.trait_of_assoc(call.def) else {
        return false;
    };
    if id.is_local() || !matches!(tcx.crate_name(id.krate).as_str(), "serde_core" | "serde") {
        return false;
    }
    if expr.span.macro_backtrace().any(|expansion| {
        matches!(expansion.kind, ExpnKind::Macro(MacroKind::Derive, _))
    }) {
        return false;
    }
    match (tcx.item_name(id).as_str(), tcx.item_name(call.def).as_str()) {
        ("Serializer", "serialize_bool") | ("Deserializer", "deserialize_bool") => true,
        ("Serialize", "serialize") | ("Deserialize", "deserialize") => {
            let arguments = match expr.kind {
                ExprKind::Call(callee, _) => {
                    let ty::FnDef(_, args) = body.ty(callee).kind() else {
                        return false;
                    };
                    args.skip_binder()
                }
                _ => body.checked.node_args(expr.hir_id),
            };
            arguments.types().next().is_some_and(crate::storage::carries)
        }
        _ => false,
    }
}
