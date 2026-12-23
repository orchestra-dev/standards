use std::{
    collections::{BTreeMap, BTreeSet},
    path::{Path, PathBuf},
};

use rustc_hir::{
    ClosureKind, Expr, ExprKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::TyCtxt;
use rustc_span::{
    SourceFileHash, SourceFileHashAlgorithm, Span, Symbol,
    def_id::{DefId, LOCAL_CRATE},
    sym,
};
use serde::Serialize;

use crate::analysis::Body;

#[derive(Eq, Ord, PartialEq, PartialOrd, Serialize)]
pub(crate) struct ByteRange {
    start: u32,
    end: u32,
}

pub(crate) type Recorded = BTreeMap<PathBuf, BTreeSet<ByteRange>>;

#[derive(Serialize)]
pub(crate) struct Source {
    path: PathBuf,
    sha256: String,
    closures: BTreeSet<ByteRange>,
}

#[derive(Serialize)]
pub(crate) struct Evidence {
    files: Vec<PathBuf>,
    sources: Vec<Source>,
}

fn is_array_from_fn(tcx: TyCtxt<'_>, definition: DefId) -> bool {
    let Some(option) = tcx.get_diagnostic_item(sym::Option) else {
        return false;
    };
    if option.krate != definition.krate {
        return false;
    }
    let full_path = tcx.def_path(definition);
    let [module, function] = full_path.data.as_slice() else {
        return false;
    };
    module.data.get_opt_name() == Some(Symbol::intern("array"))
        && function.data.get_opt_name() == Some(Symbol::intern("from_fn"))
}

fn range(tcx: TyCtxt<'_>, span: Span) -> Option<(PathBuf, ByteRange)> {
    if span.is_dummy() {
        return None;
    }
    let source = tcx.sess.source_map();
    let start = source.lookup_source_file(span.lo());
    let end = source.lookup_source_file(span.hi());
    if start.cnum != LOCAL_CRATE || start.start_pos != end.start_pos {
        return None;
    }
    let path = source
        .working_dir()
        .local_path()?
        .join(start.name.clone().into_local_path()?);
    let byte_range = ByteRange {
        start: (span.lo() - start.start_pos).0,
        end: (span.hi() - start.start_pos).0,
    };
    Some((path, byte_range))
}

pub(crate) fn inspect<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    if let ExprKind::Call(callee, [argument]) = expr.kind
        && let ExprKind::Path(path) = &callee.kind
        && let ExprKind::Closure(closure) = argument.kind
        && matches!(closure.kind, ClosureKind::Closure)
        && !expr.span.from_expansion()
        && !callee.span.from_expansion()
        && !argument.span.from_expansion()
        && let Res::Def(DefKind::Fn, definition) =
            body.checked.qpath_res(path, callee.hir_id)
        && is_array_from_fn(body.analysis.tcx, definition)
        && let Some((file, span)) = range(body.analysis.tcx, argument.span)
    {
        let _ = body
            .analysis
            .array_producers
            .entry(file)
            .or_default()
            .insert(span);
    }
}

fn verified_source(
    path: &Path,
    source: &str,
    closures: BTreeSet<ByteRange>,
) -> Option<Source> {
    let hash = SourceFileHash::new_in_memory(
        SourceFileHashAlgorithm::Sha256,
        source.as_bytes(),
    );
    Some(Source {
        path: path.to_path_buf(),
        sha256: hash.to_string().strip_prefix("sha256=")?.to_owned(),
        closures,
    })
}

pub(crate) fn sources(
    tcx: TyCtxt<'_>,
    cwd: &Path,
    mut by_path: Recorded,
) -> Evidence {
    let mut files = Vec::new();
    let mut sources = Vec::new();
    for file in tcx.sess.source_map().files().iter() {
        if file.cnum != LOCAL_CRATE {
            continue;
        }
        let Some(path) = file
            .name
            .clone()
            .into_local_path()
            .map(|name| cwd.join(name))
        else {
            continue;
        };
        if !matches!(path.extension(), Some(extension) if extension == "rs") {
            continue;
        }
        if let Some(closures) = by_path.remove(&path)
            && file.normalized_pos.is_empty()
            && let Some(source) = file.src.as_ref()
        {
            sources.extend(verified_source(&path, source, closures));
        }
        files.push(path);
    }
    Evidence { files, sources }
}
