#![feature(rustc_private)]

extern crate rustc_ast;
extern crate rustc_driver;
extern crate rustc_hir;
extern crate rustc_interface;
extern crate rustc_middle;
extern crate rustc_span;
extern crate rustc_structures;
extern crate serde;
extern crate serde_json;

mod analysis;
mod capabilities;
mod enums;
mod macros;
mod numeric;
mod operations;
mod storage;
mod traits;

use std::{
    env, fs,
    path::PathBuf,
    process::{Command, ExitCode},
};

use rustc_driver::{Callbacks, Compilation};
use rustc_interface::interface::Compiler;
use rustc_middle::ty::TyCtxt;

struct Inspect {
    directory: PathBuf,
    inventory: bool,
}

impl Callbacks for Inspect {
    fn after_analysis<'tcx>(&mut self, _: &Compiler, tcx: TyCtxt<'tcx>) -> Compilation {
        let result = numeric::exported(tcx, &self.directory).and_then(|local| {
            if env::var_os("CARGO_PRIMARY_PACKAGE").is_none() {
                return Ok(());
            }
            let fields = numeric::imported(tcx, &self.directory, local)?;
            let report = analysis::inspect(tcx, self.inventory, fields)?;
            let bytes = serde_json::to_vec(&report)?;
            let path = self.directory.join(format!("{}.json", std::process::id()));
            fs::write(path, bytes)
        });
        if let Err(error) = result {
            tcx.dcx()
                .err(format!("could not write Standards analysis: {error}"));
        }
        Compilation::Continue
    }
}

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    let Some(directory) = env::var_os("STANDARDS_RUST_REPORT") else {
        eprintln!("set STANDARDS_RUST_REPORT to the analysis output directory");
        return ExitCode::FAILURE;
    };
    if !compatible_compiler(&args) {
        eprintln!("Standards resolved analysis requires the pinned rustc {COMMIT}");
        return ExitCode::FAILURE;
    }
    let inventory = env::var_os("STANDARDS_RUST_INVENTORY").is_some_and(|value| value == "1");
    rustc_driver::catch_with_exit_code(|| {
        rustc_driver::compiler_entrypoint(
            &args,
            &mut Inspect {
                directory: directory.into(),
                inventory,
            },
        );
    })
}

const COMMIT: &str = "739adecd444342128b4ef32cbbd8352856cb1651";

fn compatible_compiler(args: &[String]) -> bool {
    let Some(compiler) = args.first() else {
        return false;
    };
    Command::new(compiler)
        .arg("-vV")
        .output()
        .is_ok_and(|output| {
            output.status.success()
                && String::from_utf8_lossy(&output.stdout)
                    .lines()
                    .any(|line| line.strip_prefix("commit-hash: ") == Some(COMMIT))
        })
}
