use rustc_hir::Expr;
use rustc_middle::ty;
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call};

pub fn inspect<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>, call: &Call<'tcx>) {
    let tcx = body.analysis.tcx;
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
