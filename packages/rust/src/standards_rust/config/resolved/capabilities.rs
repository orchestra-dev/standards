use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty::{self, TyCtxt, print::with_no_trimmed_paths};
use rustc_span::{Symbol, def_id::DefId};

use crate::analysis::Body;

fn standard_library(tcx: TyCtxt<'_>, id: DefId) -> bool {
    matches!(tcx.get_diagnostic_item(Symbol::intern("File")), Some(file) if file.krate == id.krate)
}

fn standard_module(tcx: TyCtxt<'_>, mut id: DefId) -> Option<Symbol> {
    while let Some(parent) = tcx.opt_parent(id) {
        if parent.is_crate_root() {
            return Some(tcx.item_name(id));
        }
        id = parent;
    }
    None
}

fn host_receiver(tcx: TyCtxt<'_>, value: ty::Ty<'_>) -> bool {
    let ty::Adt(definition, _) = value.peel_refs().kind() else {
        return false;
    };
    let id = definition.did();
    standard_library(tcx, id)
        && matches!(
            tcx.item_name(id).as_str(),
            "File"
                | "TcpStream"
                | "TcpListener"
                | "UdpSocket"
                | "Command"
                | "Child"
        )
}

fn host_operation(tcx: TyCtxt<'_>, id: DefId) -> bool {
    if !standard_library(tcx, id) {
        return false;
    }
    if let Some(implementation) = tcx.impl_of_assoc(id) {
        if host_receiver(
            tcx,
            tcx.type_of(implementation)
                .instantiate_identity()
                .skip_norm_wip(),
        ) {
            return true;
        }
    } else if let Some(module) = standard_module(tcx, id)
        && (matches!(module.as_str(), "fs" | "process" | "thread")
            || module.as_str() == "env"
                && matches!(
                    tcx.item_name(id).as_str(),
                    "args"
                        | "args_os"
                        | "vars"
                        | "vars_os"
                        | "var"
                        | "var_os"
                        | "set_var"
                        | "remove_var"
                        | "current_dir"
                        | "set_current_dir"
                        | "current_exe"
                        | "temp_dir"
                        | "home_dir"
                ))
    {
        return true;
    }
    matches!(
        with_no_trimmed_paths!(tcx.def_path_str(id)).as_str(),
        "std::io::stdin"
            | "std::io::stdout"
            | "std::io::stderr"
            | "std::time::Instant::now"
            | "std::time::Instant::elapsed"
            | "std::time::SystemTime::now"
            | "std::time::SystemTime::elapsed"
            | "std::path::Path::exists"
            | "std::path::Path::try_exists"
            | "std::path::Path::is_file"
            | "std::path::Path::is_dir"
            | "std::path::Path::is_symlink"
            | "std::path::Path::metadata"
            | "std::path::Path::symlink_metadata"
            | "std::path::Path::canonicalize"
            | "std::path::Path::read_dir"
            | "std::path::Path::read_link"
            | "std::fs::OpenOptions::open"
    )
}

fn resolved_function(body: &Body<'_, '_>, expr: &Expr<'_>) -> Option<DefId> {
    if matches!(expr.kind, ExprKind::MethodCall(..)) {
        return body.checked.type_dependent_def_id(expr.hir_id);
    }
    if matches!(expr.kind, ExprKind::Path(_))
        && let ty::FnDef(id, _) = body.ty(expr).kind()
    {
        return Some(*id);
    }
    None
}

pub(crate) fn expression(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    let tcx = body.analysis.tcx;
    if tcx.sess.opts.test {
        return;
    }
    let Some(id) = resolved_function(body, expr) else {
        return;
    };
    let receiver_uses_host =
        if let ExprKind::MethodCall(_, receiver, _, _) = expr.kind {
            host_receiver(tcx, body.ty(receiver))
        } else {
            false
        };
    if receiver_uses_host || host_operation(tcx, id) {
        let path = with_no_trimmed_paths!(tcx.def_path_str(id));
        body.record(
            expr.span,
            "core-host-capability",
            format!("`{path}` uses a host capability. Perform the operation in the shell and pass its data into the core"),
        );
    }
}
