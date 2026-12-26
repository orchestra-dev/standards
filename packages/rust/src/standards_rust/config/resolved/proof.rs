use rustc_middle::ty::{TyCtxt, print::with_no_trimmed_paths};
use rustc_span::{
    SourceFileHash, SourceFileHashAlgorithm, Span,
    def_id::{DefId, LOCAL_CRATE},
};
use serde::Serialize;

use crate::analysis::{Analysis, Site};

#[derive(Serialize)]
pub(crate) struct Declaration {
    name: String,
    origin: Site,
}

impl Declaration {
    pub(crate) fn of(analysis: &Analysis<'_>, id: DefId) -> Option<Self> {
        let tcx = analysis.tcx;
        let span = tcx.def_span(id);
        if span.from_expansion() || span.is_dummy() {
            return None;
        }
        Some(Self {
            name: with_no_trimmed_paths!(tcx.def_path_str(id)),
            origin: analysis.site(span)?,
        })
    }
}

#[derive(Clone, Serialize)]
pub(crate) struct SourceProof {
    source_sha256: String,
    identity_sha256: String,
    sites: usize,
}

impl SourceProof {
    pub(crate) fn new(
        tcx: TyCtxt<'_>,
        span: Span,
        identity: &impl Serialize,
    ) -> Option<Self> {
        Self::group(tcx, span, identity, 1)
    }

    pub(crate) fn group(
        tcx: TyCtxt<'_>,
        span: Span,
        identity: &impl Serialize,
        sites: usize,
    ) -> Option<Self> {
        let file = tcx.sess.source_map().lookup_source_file(span.lo());
        if file.cnum != LOCAL_CRATE || !file.normalized_pos.is_empty() {
            return None;
        }
        Some(Self {
            source_sha256: digest(file.src.as_ref()?.as_bytes())?,
            identity_sha256: digest(&serde_json::to_vec(identity).ok()?)?,
            sites,
        })
    }
}

fn digest(bytes: &[u8]) -> Option<String> {
    let hash =
        SourceFileHash::new_in_memory(SourceFileHashAlgorithm::Sha256, bytes);
    Some(hash.to_string().strip_prefix("sha256=")?.to_owned())
}
