use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    io,
    path::PathBuf,
};

use rustc_hir::{
    Expr, ExprKind, HirId, LetStmt, Node, PatKind,
    def::Res,
    intravisit::{self, Visitor},
};
use rustc_middle::ty::{
    self, Ty, TyCtxt, TypeckResults, print::with_no_trimmed_paths,
};
use rustc_span::{
    BytePos, Span, Symbol,
    def_id::{DefId, LocalDefId},
    sym,
};
use rustc_structures::CrateType;
use serde::Serialize;

use crate::{capabilities, macros, numeric, operations, storage, traits};

#[derive(Clone, Copy, Eq, PartialEq)]
pub(crate) enum Mode {
    Inventory,
    Enforce,
}

#[derive(Serialize)]
#[serde(rename_all = "lowercase")]
enum Artifact {
    Library,
    Other,
}

#[derive(Serialize)]
#[serde(rename_all = "lowercase")]
enum Profile {
    Test,
    Build,
}

#[derive(Serialize)]
pub(crate) struct Report {
    schema: u8,
    source: PathBuf,
    manifest: PathBuf,
    package: String,
    artifact: Artifact,
    profile: Profile,
    target: String,
    features: Vec<String>,
    files: Vec<PathBuf>,
    findings: Vec<Finding>,
    ordered_uses: BTreeSet<String>,
    positions: BTreeSet<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    lookups: Vec<crate::lookups::Search>,
    allowed_macros: Vec<Site>,
}

#[derive(Clone, Eq, Ord, PartialEq, PartialOrd, Serialize)]
pub(crate) struct Site {
    path: PathBuf,
    pub(crate) line: usize,
    pub(crate) column: usize,
    byte_column: u32,
    end_line: usize,
    end_column: usize,
    end_byte_column: u32,
}

#[derive(Serialize)]
pub(crate) struct Finding {
    site: Site,
    rule: &'static str,
    owner: String,
    message: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    subjects: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    proof: Option<crate::proof::SourceProof>,
}

pub(crate) struct Analysis<'tcx> {
    pub(crate) tcx: TyCtxt<'tcx>,
    pub(crate) mode: Mode,
    workspace: BTreeSet<rustc_span::def_id::CrateNum>,
    pub(crate) tests: crate::fixtures::Tests,
    pub(crate) configurations: crate::configuration::Uses<'tcx>,
    pub(crate) lookups: Vec<crate::lookups::Search>,
    pub(crate) construction: crate::constants::Construction,
    pub(crate) transitions: crate::transitions::Constructors,
    pub(crate) arithmetic: crate::model::Arithmetic,
    pub(crate) destinations: numeric::Destinations,
    pub(crate) ordered: crate::ordered::Collections,
    findings: BTreeMap<(Site, &'static str), Finding>,
    observations: BTreeSet<(Site, &'static str)>,
    pub(crate) collections: HashMap<LocalDefId, Span>,
    pub(crate) iterated: HashMap<LocalDefId, bool>,
    pub(crate) shared: Vec<(LocalDefId, Span, Option<HirId>)>,
    pub(crate) handoffs: std::collections::HashSet<HirId>,
    pub(crate) aliases: HashMap<HirId, HirId>,
    pub(crate) allowed_macros: Vec<Site>,
    pub(crate) macro_ranges: BTreeMap<BytePos, BytePos>,
}

impl<'tcx> Analysis<'tcx> {
    fn new(
        tcx: TyCtxt<'tcx>,
        mode: Mode,
        destinations: numeric::Destinations,
        ours: &impl Fn(DefId) -> bool,
    ) -> Self {
        Self {
            tcx,
            mode,
            workspace: tcx
                .crates(())
                .iter()
                .copied()
                .filter(|krate| ours(krate.as_def_id()))
                .collect(),
            tests: crate::fixtures::Tests::new(),
            collections: HashMap::new(),
            iterated: HashMap::new(),
            shared: Vec::new(),
            handoffs: std::collections::HashSet::new(),
            aliases: HashMap::new(),
            configurations: crate::configuration::Uses::default(),
            lookups: Vec::new(),
            construction: crate::constants::Construction::default(),
            transitions: HashMap::new(),
            arithmetic: crate::model::Arithmetic::default(),
            destinations,
            ordered: crate::ordered::Collections::default(),
            findings: BTreeMap::new(),
            observations: BTreeSet::new(),
            macro_ranges: BTreeMap::new(),
            allowed_macros: Vec::new(),
        }
    }

    pub(crate) fn site(&self, location: Span) -> Option<Site> {
        let span = location.source_callsite();
        if span.is_dummy() {
            return None;
        }
        let source = self.tcx.sess.source_map();
        let start = source.lookup_char_pos(span.lo());
        let end = source.lookup_char_pos(span.hi());
        Some(Site {
            path: self
                .tcx
                .sess
                .source_map()
                .working_dir()
                .local_path()?
                .join(start.file.name.clone().into_local_path()?),
            line: start.line,
            column: start.col.0 + 1,
            byte_column: (span.lo() - start.file.line_begin_pos(span.lo())).0,
            end_line: end.line,
            end_column: end.col.0 + 1,
            end_byte_column: (span.hi() - end.file.line_begin_pos(span.hi())).0,
        })
    }

    pub(crate) fn has_macro(&self, span: Span) -> bool {
        matches!(self.macro_ranges.range(..span.hi()).next_back(), Some((_, end)) if *end > span.lo())
    }

    pub(crate) fn prove(
        &mut self,
        location: (LocalDefId, Span),
        rule: &'static str,
        proof: Option<crate::proof::SourceProof>,
    ) {
        let message = proof.as_ref().map(|_| rule.into());
        self.record_unique(location, rule, message);
        if let Some(site) = self.site(location.1)
            && let Some(row) = self.findings.get_mut(&(site, rule))
        {
            row.proof = proof;
        }
    }

    pub(crate) fn external(&self, id: DefId) -> bool {
        !id.is_local() && !self.workspace.contains(&id.krate)
    }

    pub(crate) fn identity(&self, id: DefId) -> String {
        let tcx = self.tcx;
        let path = tcx.def_path(id).to_string_no_crate_verbose();
        let name = tcx.crate_name(id.krate);
        if let Some(site) = self.site(tcx.def_span(id)) {
            format!(
                "{name}{path}@{}:{}:{}",
                site.path.display(),
                site.line,
                site.column
            )
        } else {
            tcx.def_path_hash(id).0.to_hex()
        }
    }

    pub(crate) fn relate(
        &mut self,
        span: Span,
        rule: &'static str,
        ids: &[DefId],
    ) {
        let Some(site) = self.site(span) else { return };
        let subjects = ids.iter().map(|&id| self.identity(id)).collect();
        if let Some(row) = self.findings.get_mut(&(site, rule)) {
            row.subjects = subjects;
        }
    }

    pub(crate) fn record_unique(
        &mut self,
        location: (LocalDefId, Span),
        rule: &'static str,
        message: Option<String>,
    ) {
        let Some(site) = self.site(location.1) else {
            return;
        };
        let key = (site, rule);
        if !self.observations.insert(key.clone()) {
            let _ = self.findings.remove(&key);
        } else if let Some(text) = message {
            self.record(location, rule, text);
        }
    }

    pub(crate) fn record(
        &mut self,
        (id, span): (LocalDefId, Span),
        rule: &'static str,
        message: String,
    ) {
        let Some(site) = self.site(span) else { return };
        let owner = with_no_trimmed_paths!(self.tcx.def_path_str(id));
        let _ = self
            .findings
            .entry((site.clone(), rule))
            .or_insert(Finding {
                site,
                rule,
                owner,
                message,
                proof: None,
                subjects: Vec::new(),
            });
    }
}

fn local_sources(tcx: TyCtxt<'_>, cwd: &std::path::Path) -> Vec<PathBuf> {
    tcx.sess
        .source_map()
        .files()
        .iter()
        .filter(|file| file.cnum == rustc_span::def_id::LOCAL_CRATE)
        .filter_map(|file| file.name.clone().into_local_path())
        .map(|file| cwd.join(file))
        .collect()
}

pub(crate) fn inspect(
    tcx: TyCtxt<'_>,
    mode: Mode,
    destinations: numeric::Destinations,
    ours: &impl Fn(DefId) -> bool,
) -> io::Result<Report> {
    let filename = tcx
        .sess
        .local_crate_source_file()
        .and_then(|file| file.local_path().map(PathBuf::from))
        .ok_or_else(|| io::Error::other("missing local crate source"))?;
    let cwd = std::env::current_dir()?;
    let manifest = std::env::var_os("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .ok_or_else(|| io::Error::other("missing Cargo manifest folder"))?
        .join("Cargo.toml");
    let mut analysis = Analysis::new(tcx, mode, destinations, ours);
    analysis.tests = crate::fixtures::entries(tcx);
    crate::enums::pairs(&mut analysis);
    if mode == Mode::Inventory {
        analysis.transitions = crate::transitions::constructors(tcx);
        crate::model::records(&mut analysis);
    }
    crate::wire::declarations(&mut analysis);
    traits::declarations(&mut analysis, ours);
    crate::visibility::declarations(&mut analysis);
    macros::expansions(&mut analysis, ours);
    for owner in tcx.hir_body_owners() {
        if !tcx.has_typeck_results(owner) {
            continue;
        }
        let body = tcx.hir_body_owned_by(owner);
        let mut scan = Body {
            owner,
            checked: tcx.typeck_body(body.id()),
            initializers: initializers(body),
            reads: HashMap::new(),
            analysis: &mut analysis,
        };
        traits::body(&mut scan, owner);
        crate::traversal::declaration(&mut scan);
        crate::capacity::constructor(&mut scan);
        crate::fixtures::required(&mut scan, body.value);
        scan.visit_body(body);
    }
    storage::declarations(&mut analysis);
    crate::configuration::finish(&mut analysis);
    crate::ordered::finish(&mut analysis);
    crate::constants::finish(&mut analysis);
    crate::transitions::finish(&mut analysis);
    Ok(Report {
        schema: 2,
        source: cwd.join(filename),
        manifest,
        package: std::env::var("CARGO_PKG_NAME").map_err(io::Error::other)?,
        artifact: if tcx.crate_types().iter().any(|kind| {
            matches!(
                kind,
                CrateType::Rlib
                    | CrateType::Dylib
                    | CrateType::StaticLib
                    | CrateType::Cdylib
            )
        }) {
            Artifact::Library
        } else {
            Artifact::Other
        },
        profile: if tcx.sess.opts.test {
            Profile::Test
        } else {
            Profile::Build
        },
        target: tcx.sess.opts.target_triple.to_string(),
        features: tcx
            .sess
            .config
            .iter()
            .filter(|(name, _)| *name == sym::feature)
            .filter_map(|(_, value)| *value)
            .map(|value| value.to_string())
            .collect(),
        files: local_sources(tcx, &cwd),
        ordered_uses: analysis
            .ordered
            .keys
            .iter()
            .map(|&id| analysis.identity(id))
            .collect(),
        positions: analysis
            .ordered
            .positional
            .iter()
            .map(|&id| analysis.identity(id))
            .collect(),
        findings: analysis.findings.into_values().collect(),
        lookups: analysis.lookups,
        allowed_macros: analysis.allowed_macros,
    })
}

pub(crate) struct Body<'a, 'tcx> {
    pub(crate) owner: LocalDefId,
    pub(crate) checked: &'tcx TypeckResults<'tcx>,
    pub(crate) reads: HashMap<(HirId, HirId, Ty<'tcx>), Symbol>,
    initializers: HashMap<HirId, &'tcx Expr<'tcx>>,
    pub(crate) analysis: &'a mut Analysis<'tcx>,
}

pub(crate) struct Call<'tcx> {
    pub(crate) def: DefId,
    pub(crate) receiver: Option<&'tcx Expr<'tcx>>,
    pub(crate) args: &'tcx [Expr<'tcx>],
}

impl<'tcx> Call<'tcx> {
    pub(crate) fn resolved(
        checked: &TypeckResults<'tcx>,
        expr: &'tcx Expr<'tcx>,
    ) -> Option<Self> {
        if let ExprKind::Call(callee, args) = expr.kind
            && let ty::FnDef(def, _) = checked.expr_ty(callee).kind()
        {
            return Some(Self {
                def: *def,
                receiver: None,
                args,
            });
        }
        let ExprKind::MethodCall(_, receiver, args, _) = expr.kind else {
            return None;
        };
        let def = checked.type_dependent_def_id(expr.hir_id)?;
        Some(Self {
            def,
            receiver: Some(receiver),
            args,
        })
    }

    pub(crate) fn inherent(
        &self,
        tcx: TyCtxt<'tcx>,
        family: Symbol,
        name: Symbol,
    ) -> bool {
        let Some(implementation) = tcx.impl_of_assoc(self.def) else {
            return false;
        };
        let ty::Adt(owner, _) = tcx
            .type_of(implementation)
            .instantiate_identity()
            .skip_norm_wip()
            .kind()
        else {
            return false;
        };
        tcx.impl_opt_trait_ref(implementation).is_none()
            && tcx.is_diagnostic_item(family, owner.did())
            && tcx.item_name(self.def) == name
    }

    pub(crate) fn first(&self) -> Option<&'tcx Expr<'tcx>> {
        self.receiver.or_else(|| self.args.first())
    }
}

impl<'tcx> Body<'_, 'tcx> {
    pub(crate) fn record(
        &mut self,
        span: Span,
        rule: &'static str,
        message: String,
    ) {
        self.analysis.record((self.owner, span), rule, message);
    }

    pub(crate) fn ty(&self, expr: &Expr<'_>) -> Ty<'tcx> {
        self.checked.expr_ty(expr)
    }

    pub(crate) fn immutable_local(&self, value: &Expr<'tcx>) -> Option<HirId> {
        let ExprKind::Path(ref path) = value.kind else {
            return None;
        };
        let Res::Local(id) = self.checked.qpath_res(path, value.hir_id) else {
            return None;
        };
        if let Node::Pat(pat) = self.analysis.tcx.hir_node(id)
            && let PatKind::Binding(mode, _, _, _) = pat.kind
            && !mode.1.is_mut()
        {
            Some(id)
        } else {
            None
        }
    }

    fn initializer(&self, expr: &Expr<'tcx>) -> Option<&'tcx Expr<'tcx>> {
        let ExprKind::Path(ref path) = expr.kind else {
            return None;
        };
        let Res::Local(id) = self.checked.qpath_res(path, expr.hir_id) else {
            return None;
        };
        self.initializers.get(&id).copied()
    }

    pub(crate) fn initialized(
        &self,
        expr: &'tcx Expr<'tcx>,
    ) -> &'tcx Expr<'tcx> {
        let mut value = expr.peel_blocks();
        while let Some(initializer) = self.initializer(value) {
            value = initializer.peel_blocks();
        }
        value
    }

    pub(crate) fn call(&self, expr: &'tcx Expr<'tcx>) -> Option<Call<'tcx>> {
        Call::resolved(self.checked, expr)
    }
}

pub(crate) fn iterator(body: &Body<'_, '_>, call: &Call<'_>) -> Option<Symbol> {
    let tcx = body.analysis.tcx;
    let owner = tcx.trait_of_assoc(call.def)?;
    if tcx.is_diagnostic_item(sym::Iterator, owner) {
        Some(tcx.item_name(call.def))
    } else {
        None
    }
}

pub(crate) fn initializers<'tcx>(
    body: &'tcx rustc_hir::Body<'tcx>,
) -> HashMap<HirId, &'tcx Expr<'tcx>> {
    let mut bindings = Bindings(HashMap::new());
    bindings.visit_body(body);
    bindings.0
}

struct Bindings<'tcx>(HashMap<HirId, &'tcx Expr<'tcx>>);

impl<'tcx> Visitor<'tcx> for Bindings<'tcx> {
    fn visit_local(&mut self, local: &'tcx LetStmt<'tcx>) {
        if let PatKind::Binding(mode, id, _, None) = local.pat.kind
            && !mode.1.is_mut()
            && let Some(value) = local.init
        {
            let _ = self.0.insert(id, value);
        }
        intravisit::walk_local(self, local);
    }
}

impl<'tcx> Visitor<'tcx> for Body<'_, 'tcx> {
    fn visit_local(&mut self, local: &'tcx LetStmt<'tcx>) {
        storage::binding(self, local);
        intravisit::walk_local(self, local);
    }

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) {
        let resolved = self.call(expr);
        if let Some(call) = &resolved {
            operations::inspect(self, expr, call);
            numeric::operation(self, call);
            crate::tables::search(self, expr, call);
        }
        if self.analysis.mode == Mode::Inventory
            && let Some(call) = &resolved
        {
            crate::configuration::inspect(self, expr, call);
            crate::lookups::inspect(self, expr, call);
            crate::cycles::search(self, expr, call);
            crate::transitions::observe(self, call);
        }
        traits::arithmetic_expression(self, expr);
        crate::sequences::index(self, expr);
        crate::model::expression(self, expr);
        crate::constants::expression(self, expr);
        crate::selection::expression(self, expr);
        crate::predicates::expression(self, expr);
        crate::ordered::expression(self, expr, resolved.as_ref());
        crate::guard_fallback::expression(self, expr);
        crate::map_entries::expression(self, expr);
        crate::hash_order::expression(self, expr, resolved.as_ref());
        if self.analysis.mode == Mode::Inventory {
            crate::configuration::assignment(self, expr);
            crate::mapping::expression(self, expr);
            crate::payload::expression(self, expr);
            crate::runs::write(self, expr);
            crate::keyed::expression(self, expr);
            crate::priority::expression(self, expr);
            crate::progression::expression(self, expr);
        }
        capabilities::expression(self, expr);
        storage::expression(self, expr);
        numeric::expression(self, expr);
        intravisit::walk_expr(self, expr);
    }
}
