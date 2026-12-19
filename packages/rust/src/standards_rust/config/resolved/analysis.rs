use std::{
    collections::{BTreeMap, HashMap},
    io,
    path::PathBuf,
};

use rustc_hir::{
    Expr, ExprKind, HirId, LetStmt, PatKind,
    def::Res,
    intravisit::{self, Visitor},
};
use rustc_middle::ty::{self, Ty, TyCtxt, TypeckResults, print::with_no_trimmed_paths};
use rustc_span::{
    Span, Symbol,
    def_id::{DefId, LocalDefId},
    sym,
};
use rustc_structures::CrateType;
use serde::Serialize;

use crate::{capabilities, macros, numeric, operations, storage, traits};

#[derive(Serialize)]
pub struct Report {
    schema: u8,
    source: PathBuf,
    manifest: PathBuf,
    package: String,
    library: bool,
    test: bool,
    target: String,
    features: Vec<String>,
    files: Vec<PathBuf>,
    findings: Vec<Finding>,
    allowed_macros: Vec<Site>,
}

#[derive(Clone, Eq, Ord, PartialEq, PartialOrd, Serialize)]
pub struct Site {
    path: PathBuf,
    line: usize,
    column: usize,
    byte_column: u32,
    end_line: usize,
    end_column: usize,
    end_byte_column: u32,
}

#[derive(Serialize)]
pub struct Finding {
    site: Site,
    rule: &'static str,
    owner: String,
    message: String,
}

pub struct Analysis<'tcx> {
    pub tcx: TyCtxt<'tcx>,
    pub inventory: bool,
    pub destinations: numeric::Destinations,
    findings: BTreeMap<(Site, &'static str), Finding>,
    pub allowed_macros: Vec<Site>,
}

impl Analysis<'_> {
    pub fn site(&self, span: Span) -> Option<Site> {
        let span = span.source_callsite();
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

    pub fn record(&mut self, owner: LocalDefId, span: Span, rule: &'static str, message: String) {
        let Some(site) = self.site(span) else { return };
        let owner = with_no_trimmed_paths!(self.tcx.def_path_str(owner));
        self.findings
            .entry((site.clone(), rule))
            .or_insert(Finding {
                site,
                rule,
                owner,
                message,
            });
    }
}

pub fn inspect(tcx: TyCtxt<'_>, inventory: bool, destinations: numeric::Destinations) -> io::Result<Report> {
    let source = tcx
        .sess
        .local_crate_source_file()
        .and_then(|file| file.local_path().map(PathBuf::from))
        .ok_or_else(|| io::Error::other("missing local crate source"))?;
    let cwd = std::env::current_dir()?;
    let source = cwd.join(source);
    let files = tcx
        .sess
        .source_map()
        .files()
        .iter()
        .filter_map(|file| file.name.clone().into_local_path())
        .map(|file| cwd.join(file))
        .collect();
    let manifest = std::env::var_os("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .ok_or_else(|| io::Error::other("missing Cargo manifest folder"))?
        .join("Cargo.toml");
    let mut analysis = Analysis {
        tcx,
        inventory,
        destinations,
        findings: BTreeMap::new(),
        allowed_macros: Vec::new(),
    };
    if inventory {
        crate::enums::pairs(&mut analysis);
    }
    traits::declarations(&mut analysis);
    storage::declarations(&mut analysis);
    macros::expansions(&mut analysis);
    for owner in tcx.hir_body_owners() {
        if !tcx.has_typeck_results(owner) {
            continue;
        }
        let body = tcx.hir_body_owned_by(owner);
        let mut bindings = Bindings(HashMap::new());
        bindings.visit_body(body);
        let mut scan = Body {
            owner,
            checked: tcx.typeck_body(body.id()),
            initializers: bindings.0,
            analysis: &mut analysis,
        };
        traits::body(&mut scan, owner);
        scan.visit_body(body);
    }
    Ok(Report {
        schema: 1,
        source,
        manifest,
        package: std::env::var("CARGO_PKG_NAME").map_err(io::Error::other)?,
        library: tcx.crate_types().iter().any(|kind| {
            matches!(
                kind,
                CrateType::Rlib | CrateType::Dylib | CrateType::StaticLib | CrateType::Cdylib
            )
        }),
        test: tcx.sess.opts.test,
        target: tcx.sess.opts.target_triple.to_string(),
        features: tcx
            .sess
            .config
            .iter()
            .filter_map(|(name, value)| (*name == sym::feature).then_some(*value).flatten())
            .map(|value| value.to_string())
            .collect(),
        files,
        findings: analysis.findings.into_values().collect(),
        allowed_macros: analysis.allowed_macros,
    })
}

pub struct Body<'a, 'tcx> {
    pub owner: LocalDefId,
    pub checked: &'tcx TypeckResults<'tcx>,
    initializers: HashMap<HirId, &'tcx Expr<'tcx>>,
    pub analysis: &'a mut Analysis<'tcx>,
}

pub struct Call<'tcx> {
    pub def: DefId,
    pub receiver: Option<&'tcx Expr<'tcx>>,
    pub args: &'tcx [Expr<'tcx>],
}

impl<'tcx> Call<'tcx> {
    pub fn resolved(checked: &TypeckResults<'tcx>, expr: &'tcx Expr<'tcx>) -> Option<Call<'tcx>> {
        match expr.kind {
            ExprKind::Call(callee, args) => {
                let ty::FnDef(def, _) = checked.expr_ty(callee).kind() else {
                    return None;
                };
                Some(Call {
                    def: *def,
                    receiver: None,
                    args,
                })
            }
            ExprKind::MethodCall(_, receiver, args, _) => {
                let def = checked.type_dependent_def_id(expr.hir_id)?;
                Some(Call {
                    def,
                    receiver: Some(receiver),
                    args,
                })
            }
            _ => None,
        }
    }

    pub fn inherent(&self, tcx: TyCtxt<'tcx>, family: Symbol, name: Symbol) -> bool {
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

    pub fn first(&self) -> Option<&'tcx Expr<'tcx>> {
        self.receiver.or_else(|| self.args.first())
    }
}

impl<'tcx> Body<'_, 'tcx> {
    pub fn record(&mut self, span: Span, rule: &'static str, message: String) {
        self.analysis.record(self.owner, span, rule, message);
    }

    pub fn ty(&self, expr: &Expr<'_>) -> Ty<'tcx> {
        self.checked.expr_ty(expr)
    }

    pub fn initialized(&self, mut expr: &'tcx Expr<'tcx>) -> &'tcx Expr<'tcx> {
        loop {
            expr = expr.peel_blocks();
            let ExprKind::Path(ref path) = expr.kind else {
                return expr;
            };
            let Res::Local(id) = self.checked.qpath_res(path, expr.hir_id) else {
                return expr;
            };
            let Some(value) = self.initializers.get(&id) else {
                return expr;
            };
            expr = value;
        }
    }

    pub fn call(&self, expr: &'tcx Expr<'tcx>) -> Option<Call<'tcx>> {
        Call::resolved(self.checked, expr)
    }
}

struct Bindings<'tcx>(HashMap<HirId, &'tcx Expr<'tcx>>);

impl<'tcx> Visitor<'tcx> for Bindings<'tcx> {
    fn visit_local(&mut self, local: &'tcx LetStmt<'tcx>) {
        if let PatKind::Binding(mode, id, _, None) = local.pat.kind
            && !mode.1.is_mut()
            && let Some(value) = local.init
        {
            self.0.insert(id, value);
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
        if let Some(call) = self.call(expr) {
            operations::inspect(self, expr, &call);
            numeric::operation(self, &call);
        }
        capabilities::expression(self, expr);
        storage::expression(self, expr);
        numeric::expression(self, expr);
        intravisit::walk_expr(self, expr);
    }
}
