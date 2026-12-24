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

mod admission;
mod analysis;
mod capabilities;
mod enums;
mod integer_masks;
mod macros;
mod model;
mod numeric;
mod operations;
mod ordinals;
mod sequences;
mod serialized;
mod storage;
mod traits;
mod wire;

use std::{
    env, fs, io,
    path::PathBuf,
    process::{Command, ExitCode},
};

use rustc_driver::{Callbacks, Compilation};
use rustc_interface::interface::Compiler;
use rustc_middle::ty::TyCtxt;

struct Inspect {
    directory: PathBuf,
    mode: analysis::Mode,
}

impl Inspect {
    fn write_report(&self, tcx: TyCtxt<'_>) -> io::Result<()> {
        let fields = numeric::destinations(tcx, &self.directory)?;
        if env::var_os("CARGO_PRIMARY_PACKAGE").is_none() {
            return Ok(());
        }
        let report = analysis::inspect(tcx, self.mode, fields)?;
        let bytes = serde_json::to_vec(&report)?;
        let path = self.directory.join(format!("{}.json", std::process::id()));
        fs::write(path, bytes)
    }
}

impl Callbacks for Inspect {
    fn config(&mut self, config: &mut rustc_interface::interface::Config) {
        if self.mode == analysis::Mode::Inventory {
            config.opts.unstable_opts.src_hash_algorithm =
                Some(rustc_span::SourceFileHashAlgorithm::Sha256);
        }
    }

    fn after_analysis(&mut self, _: &Compiler, tcx: TyCtxt<'_>) -> Compilation {
        if let Err(error) = self.write_report(tcx) {
            let _ = tcx
                .dcx()
                .err(format!("could not write Standards analysis: {error}"));
        }
        Compilation::Continue
    }
}

fn main() -> Result<ExitCode, String> {
    let args: Vec<_> = env::args().skip(1).collect();
    let directory = env::var_os("STANDARDS_RUST_REPORT")
        .ok_or("set STANDARDS_RUST_REPORT to the analysis output directory")?;
    if !compatible_compiler(&args) {
        return Err(format!(
            "Standards resolved analysis requires the pinned rustc {COMMIT}"
        ));
    }
    let mode = if matches!(env::var_os("STANDARDS_RUST_INVENTORY"), Some(value) if value == "1")
    {
        analysis::Mode::Inventory
    } else {
        analysis::Mode::Enforce
    };
    Ok(rustc_driver::catch_with_exit_code(|| {
        rustc_driver::compiler_entrypoint(
            &args,
            &mut Inspect {
                directory: directory.into(),
                mode,
            },
        );
    }))
}

const COMMIT: &str = "739adecd444342128b4ef32cbbd8352856cb1651";

fn compatible_compiler(args: &[String]) -> bool {
    let Some(compiler) = args.first() else {
        return false;
    };
    let Ok(output) = Command::new(compiler).arg("-vV").output() else {
        return false;
    };
    output.status.success()
        && String::from_utf8_lossy(&output.stdout)
            .lines()
            .any(|line| line.strip_prefix("commit-hash: ") == Some(COMMIT))
}
