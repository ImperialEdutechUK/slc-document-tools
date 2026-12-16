"use client";

import {
  DragEvent,
  FormEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

type Tab = "formatter" | "gel-formatter" | "course-images" | "word-pdf" | "pdf-editor" | "pdf-replace" | "pdf-cover-text";

type JobResponse = {
  id: string;
  job_type: string;
  status: string;
  original_filename?: string | null;
  output_filename?: string | null;
  download_url?: string | null;
  report_url?: string | null;
  report?: string | null;
  details?: Record<string, any>;
  error_message?: string | null;
};

type EditableParagraph = {
  index: number;
  text: string;
  style: string;
  list_type: "bullet" | "number" | "none";
  page_break_before: boolean;
  keep_together: boolean;
};

const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8080"
).replace(/\/$/, "");

function apiUrl(path?: string | null) {
  if (!path) return "#";
  return path.startsWith("http") ? path : `${API_BASE}${path}`;
}

async function apiRequest(path: string, options: RequestInit) {
  const response = await fetch(`${API_BASE}${path}`, options);
  const payload = await response.json().catch(() => ({}));

  if (!response.ok) {
    if (response.status === 404 && path === "/api/v1/gel-formatter/format") {
      if (!response.headers.get("content-type")?.includes("application/json")) {
        throw new Error(
          "The configured backend is not serving the API. Check its deployment URL, then try again."
        );
      }
      throw new Error(
        "GEL Formatter is not available on the connected backend. Deploy the updated backend to the active environment, then try again."
      );
    }
    throw new Error(
      payload.detail ||
        payload.error ||
        "The request could not be completed."
    );
  }

  return payload;
}

async function responseError(response: Response, fallback: string) {
  const payload = await response.json().catch(() => ({}));
  return payload.detail || payload.error || fallback;
}

/* -------------------------------------------------------
   FILE / DRAG AND DROP HELPERS
------------------------------------------------------- */

function fileMatchesAccept(file: File, accept: string) {
  if (!accept.trim()) return true;

  const rules = accept
    .split(",")
    .map((rule) => rule.trim().toLowerCase())
    .filter(Boolean);

  const filename = file.name.toLowerCase();
  const mime = file.type.toLowerCase();

  return rules.some((rule) => {
    if (rule.startsWith(".")) {
      return filename.endsWith(rule);
    }

    if (rule.endsWith("/*")) {
      const prefix = rule.slice(0, -1);
      return mime.startsWith(prefix);
    }

    return mime === rule;
  });
}

function FileField({
  label,
  accept,
  multiple = false,
  onChange,
  help,
}: {
  label: string;
  accept: string;
  multiple?: boolean;
  onChange: (files: File[]) => void;
  help?: string;
}) {
  const [dragging, setDragging] = useState(false);
  const [dropError, setDropError] = useState("");
  const dragDepth = useRef(0);

  function processFiles(files: File[]) {
    setDropError("");

    const accepted = files.filter((file) =>
      fileMatchesAccept(file, accept)
    );

    const rejected = files.filter(
      (file) => !fileMatchesAccept(file, accept)
    );

    if (accepted.length === 0) {
      setDropError("Unsupported file type.");
      return;
    }

    if (rejected.length > 0) {
      setDropError(
        `${rejected.length} unsupported file${
          rejected.length === 1 ? "" : "s"
        } ignored.`
      );
    }

    if (multiple) {
      onChange(accepted);
    } else {
      onChange([accepted[0]]);
    }
  }

  function handleDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    event.stopPropagation();

    dragDepth.current = 0;
    setDragging(false);

    const files = Array.from(event.dataTransfer.files || []);
    if (!files.length) return;

    processFiles(files);
  }

  function handleDragEnter(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    event.stopPropagation();

    dragDepth.current += 1;
    setDragging(true);
  }

  function handleDragOver(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    event.stopPropagation();

    event.dataTransfer.dropEffect = "copy";
    setDragging(true);
  }

  function handleDragLeave(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    event.stopPropagation();

    dragDepth.current -= 1;

    if (dragDepth.current <= 0) {
      dragDepth.current = 0;
      setDragging(false);
    }
  }

  return (
    <div className="file-field">
      <span className="field-label">{label}</span>

      <label
        className={`drop-zone ${dragging ? "dragging" : ""}`}
        onDragEnter={handleDragEnter}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        <span className="upload-icon" aria-hidden="true">{dragging ? "↓" : "⇧"}</span>

        <span className="drop-zone-title">
          {dragging
            ? multiple
              ? "Drop files here"
              : "Drop file here"
            : multiple
            ? "Drop files here or browse"
            : "Drop a file here or browse"}
        </span>

        <small>{help}</small>

        <input
          type="file"
          aria-label={label}
          accept={accept}
          multiple={multiple}
          onChange={(event) => {
            const selected = Array.from(event.target.files || []);

            if (selected.length) {
              processFiles(selected);
            }

            event.target.value = "";
          }}
        />
      </label>

      {dropError && <small className="file-error">{dropError}</small>}
    </div>
  );
}

/* -------------------------------------------------------
   RESULT CARD
------------------------------------------------------- */

function JobResult({
  job,
  title = "Output ready",
  downloadLabel = "Download output",
  showValidationReport = true,
}: {
  job: JobResponse;
  title?: string;
  downloadLabel?: string;
  showValidationReport?: boolean;
}) {
  return (
    <section className="result-card">
      <div>
        <span className="success-dot" />
        <strong>{title}</strong>
        <p>{job.output_filename}</p>
        {job.details?.build && (
          <small>Backend build: {job.details.build}</small>
        )}
      </div>

      <div className="result-actions">
        {job.download_url && (
          <a
            className="button primary"
            href={apiUrl(job.download_url)}
          >
            {downloadLabel}
          </a>
        )}

        {showValidationReport && job.report_url && (
          <a
            className="button secondary"
            href={apiUrl(job.report_url)}
          >
            Validation report
          </a>
        )}
      </div>
    </section>
  );
}

/* -------------------------------------------------------
   DOCUMENT FORMATTER + PREVIEW + PDF EXPORT
------------------------------------------------------- */

function qualityLabel(status: string) {
  return ({ review_required: "Review required", incomplete: "Checks incomplete", passed_checks: "Automated checks passed" } as Record<string, string>)[status] || status;
}

function FormatterQualityPanel({ job, batch, locked, onRevision, onWorking }: {
  job: JobResponse; batch: boolean; locked: boolean; onRevision: (job: JobResponse) => void; onWorking: (busy: boolean) => void;
}) {
  const [working, setWorkingState] = useState(false);
  function setWorking(value: boolean) { setWorkingState(value); onWorking(value); }
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [chapter, setChapter] = useState("");
  const [chapters, setChapters] = useState<string[]>([]);
  const [paragraphs, setParagraphs] = useState<EditableParagraph[]>([]);
  const [selection, setSelection] = useState<number[]>([]);
  const [action, setAction] = useState("heading1");
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const [preview, setPreview] = useState("");
  const [footer, setFooter] = useState({ course_text: "", copyright_text: "", page_label: " | Page", page_offset: 0, course_offset: 0, copyright_offset: 0, footer_parts: 0 });
  const [footerLoaded, setFooterLoaded] = useState(false);
  const [footerSaving, setFooterSaving] = useState(false);
  const endpoint = `/api/v1/formatter/jobs/${job.id}`;
  const quality = job.details?.quality;
  const pdfUrl = job.details?.qa_stale ? undefined : job.details?.qa_pdf?.url;
  const chaptersQA = Object.values(quality?.chapters ?? {}) as { findings?: { code: string; message: string }[] }[];
  const exportErrors = [...new Set(chaptersQA.flatMap(chapter =>
    (chapter.findings ?? []).filter(finding => finding.code === "render_failed").map(finding => finding.message)
  ))];
  const formattingFailures: { filename: string; reason: string }[] = batch ? job.details?.failures ?? [] : [];
  const linkedWarnings: string[] = job.details?.linked_images?.warnings ?? [];
  const failedImageDownloads = batch ? job.details?.linked_images?.failed ?? 0 : 0;

  useEffect(() => {
    let active = true;
    setParagraphs([]); setSelection([]); setDraft(""); setPreview("");
    setError("");
    if (!batch) return;
    apiRequest(`${endpoint}/chapters`, { method: "GET" }).then(result => {
      if (!active) return;
      const names: string[] = result.chapters || [];
      setChapters(names);
      setChapter(previous => names.includes(previous) ? previous : (names[0] || ""));
    }).catch(err => { if (active) setError(err instanceof Error ? err.message : "Unable to list chapters."); });
    return () => { active = false; };
  }, [job.id, batch, endpoint]);
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);

  useEffect(() => {
    let active = true;
    setFooterLoaded(false);
    if (batch || !job.download_url || !job.output_filename?.toLowerCase().endsWith(".docx")) return;
    apiRequest(`/api/v1/jobs/${job.id}/footer-settings`, { method: "GET" })
      .then(result => { if (active) { setFooter(result); setFooterLoaded(true); } })
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Footer settings could not be loaded."); });
    return () => { active = false; };
  }, [batch, job.id, job.download_url, job.output_filename]);

  async function run(mode: "full" | "agent") {
    setWorking(true); setError(""); setStatus(mode === "agent" ? "Running formatting agent…" : "Checking current documents…");
    try {
      const result = await apiRequest(`${endpoint}/quality`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode }) });
      onRevision(result);
      setStatus("QA finished.");
    } catch (err) { setError(err instanceof Error ? err.message : "QA failed."); setStatus(""); }
    finally { setWorking(false); }
  }

  function chooseChapter(name: string) {
    setChapter(name); setParagraphs([]); setSelection([]); setDraft(""); setPreview(""); setSearch("");
  }

  async function loadChapter(showPreview: boolean) {
    if (!chapter) return;
    setWorking(true); setError("");
    const query = `?chapter=${encodeURIComponent(chapter)}`;
    try {
      if (showPreview) {
        const response = await fetch(apiUrl(`${endpoint}/chapter-preview${query}`));
        if (!response.ok) throw new Error(await responseError(response, "Chapter preview failed."));
        setPreview(URL.createObjectURL(await response.blob()));
      } else {
        const result = await apiRequest(`${endpoint}/chapter-paragraphs${query}`, { method: "GET" });
        setParagraphs(result.paragraphs || []); setSelection([]); setDraft("");
      }
    } catch (err) { setError(err instanceof Error ? err.message : "Chapter could not be opened."); }
    finally { setWorking(false); }
  }

  function toggle(index: number) {
    const next = selection.includes(index) ? selection.filter(i => i !== index) : [...selection, index];
    setSelection(next);
    setDraft(next.length === 1 ? paragraphs.find(p => p.index === next[0])?.text || "" : "");
  }

  async function saveChapter() {
    setWorking(true); setError(""); setStatus("");
    try {
      const result = await apiRequest(`${endpoint}/chapter-edit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chapter, action, paragraph_indices: selection, ...(action === "replace_text" ? { text: draft } : {}) }) });
      onRevision(result);
      setStatus("Chapter saved in a new batch revision. Structural QA refreshed; run Full QA again before PDF export.");
    } catch (err) { setError(err instanceof Error ? err.message : "Chapter edit failed."); }
    finally { setWorking(false); }
  }

  async function saveFooter() {
    setFooterSaving(true); setError("");
    try {
      const result = await apiRequest(`/api/v1/jobs/${job.id}/edit-footer`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          course_text: footer.course_text,
          copyright_text: footer.copyright_text,
          page_label: footer.page_label,
          page_offset: footer.page_offset,
          course_offset: footer.course_offset,
          copyright_offset: footer.copyright_offset,
        }),
      });
      onRevision(result);
      setStatus("Footer saved in a new document revision.");
    } catch (err) { setError(err instanceof Error ? err.message : "Footer edit failed."); }
    finally { setFooterSaving(false); }
  }

  const disabled = working || locked;
  const visible = paragraphs.filter(p => `${p.text} ${p.style}`.toLowerCase().includes(search.toLowerCase()));
  return (
    <section className="card formatter-qa">
      <h3>Quality assurance and PDF export</h3>
      {job.details?.qa_stale && <div className="qa-notice">The document has changed. Previous QA and PDF results are no longer current.</div>}
      <div className="qa-actions">
        <button type="button" className="button primary" disabled={disabled} onClick={() => run("full")}>{batch ? "Generate PDF ZIP" : "Full QA & PDF export"}</button>
        <button type="button" className="button secondary" disabled={disabled} onClick={() => run("agent")}>Run formatter agent</button>
        {job.download_url && (
          <a className="button secondary" href={apiUrl(job.download_url)}>
            {batch ? "Download Word documents (ZIP)" : "Download Word document (DOCX)"}
          </a>
        )}
        {pdfUrl && (
          <a className="button primary" href={apiUrl(pdfUrl)}>
            {batch ? "Download generated PDFs (ZIP)" : "Download checked PDF"}
          </a>
        )}
      </div>
      {error && <div className="error-box" role="alert">{error}</div>}
      {batch && exportErrors.length > 0 && <div className="qa-notice" role="status">
        <strong>{pdfUrl ? "Some PDFs could not be exported." : "PDF ZIP unavailable."}</strong>
        {exportErrors.map(message => <p key={message}>{message}</p>)}
      </div>}
      {formattingFailures.length > 0 && (
        <div className="qa-notice" role="alert">
          <strong>Chapters that could not be formatted</strong>
          <ul>
            {formattingFailures.map(({ filename, reason }, index) => (
              <li key={index}><strong>{filename}</strong> — {reason}</li>
            ))}
          </ul>
        </div>
      )}
      {failedImageDownloads > 0 && (
        <p className="qa-notice" role="alert">
          Linked-image downloads failed for {failedImageDownloads} image(s) in this batch.
        </p>
      )}
      {linkedWarnings.length > 0 && (
        <div className="qa-notice" role="alert">
          <strong>Linked-image warnings</strong>
          <ul>{linkedWarnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
        </div>
      )}
      {status && <p role="status" className="qa-notice">{status}</p>}
      {quality && <div className="qa-overview" role="status">
        <strong className={`qa-state ${quality.status}`}>{qualityLabel(quality.status)}</strong>
        {quality.pdf_expected > 0 && <span>{quality.pdf_count} of {quality.pdf_expected} eligible PDFs generated</span>}
      </div>}
      {!batch && footerLoaded && footer.footer_parts > 0 && <section className="editor-subpanel card">
        <h4>Footer editor</h4>
        <p>Edit the footer text and make small horizontal position adjustments. The page-number format remains branded.</p>
        <div className="footer-editor-grid">
          <label className="input-label">Course / centre text<input value={footer.course_text} disabled={disabled || footerSaving} onChange={event => setFooter(current => ({ ...current, course_text: event.target.value }))} /></label>
          <label className="input-label">Copyright text<input value={footer.copyright_text} disabled={disabled || footerSaving} onChange={event => setFooter(current => ({ ...current, copyright_text: event.target.value }))} /></label>
          <label className="input-label">Page label<input value={footer.page_label} disabled={true} readOnly /></label>
        </div>
        <div className="footer-position-section">
          <div className="footer-position-heading"><div><strong>Footer position</strong><span>Use small steps to nudge each item horizontally.</span></div></div>
          <div className="footer-position-grid">
            {([["course_offset", "Course"], ["copyright_offset", "Copyright"], ["page_offset", "Page"]] as const).map(([key, label]) => (
              <div className="footer-position-control" key={key}><span className="footer-position-label">{label}</span><div className="footer-position-stepper"><button type="button" className="position-button" disabled={disabled || footerSaving || footer[key] <= -6} onClick={() => setFooter(current => ({ ...current, [key]: current[key] - 1 }))}>← Move left</button><output>{footer[key] === 0 ? "Default" : `${footer[key] > 0 ? "+" : ""}${footer[key]} step${Math.abs(footer[key]) === 1 ? "" : "s"}`}</output><button type="button" className="position-button" disabled={disabled || footerSaving || footer[key] >= 6} onClick={() => setFooter(current => ({ ...current, [key]: current[key] + 1 }))}>Move right →</button></div></div>
            ))}
          </div>
        </div>
        <div className="editor-subpanel-actions"><button type="button" className="button primary" disabled={disabled || footerSaving} onClick={saveFooter}>{footerSaving ? "Saving footer…" : "Save footer"}</button></div>
      </section>}
      {batch && <div className="qa-batch-editor">
        <h4>Batch chapter editor</h4><p>Open and edit formatted chapters without extracting or re-uploading the course ZIP. Skipped assignment files are not edited or exported.</p>
        <label className="input-label">Formatted chapter<select value={chapter} disabled={disabled} onChange={event => chooseChapter(event.target.value)}><option value="">Select chapter</option>{chapters.map(name => <option key={name} value={name}>{name.replace(/^formatted\//, "")}</option>)}</select></label>
        <div className="qa-actions"><button type="button" className="button secondary" disabled={disabled || !chapter} onClick={() => loadChapter(true)}>Preview chapter</button><button type="button" className="button secondary" disabled={disabled || !chapter} onClick={() => loadChapter(false)}>Load paragraph editor</button></div>
        {preview && <iframe className="document-preview" src={preview} title="Batch chapter preview" />}
        {paragraphs.length > 0 && <>
          <label className="input-label">Find paragraph<input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search text or style" /></label>
          <div className="qa-paragraphs">{visible.map(p => <label key={p.index} className="qa-paragraph"><input type="checkbox" disabled={disabled} checked={selection.includes(p.index)} onChange={() => toggle(p.index)} /><span><small>{p.style} · paragraph {p.index}</small>{p.text}</span></label>)}</div>
          <div className="qa-actions"><label className="input-label">Edit action<select value={action} disabled={disabled} onChange={event => setAction(event.target.value)}>{Object.entries({ heading1: "Heading 1", heading2: "Heading 2", heading3: "Heading 3", normal: "Normal text", bullets: "Bullets", numbering: "Numbering", page_break_before: "Start new page", remove_page_break_before: "Remove page break", keep_together: "Keep paragraph together", allow_split: "Allow paragraph split", blank_line_before: "Add blank line above", blank_line_after: "Add blank line below", replace_text: "Replace paragraph text", update_toc: "Rebuild Table of Contents" }).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <button type="button" className="button primary" disabled={disabled || (action !== "update_toc" && selection.length === 0) || (action === "replace_text" && selection.length !== 1)} onClick={saveChapter}>Save chapter edit</button></div>
          {action === "replace_text" && <label className="input-label">Replacement text<textarea value={draft} disabled={disabled || selection.length !== 1} onChange={event => setDraft(event.target.value)} rows={5} /></label>}
        </>}
      </div>}
    </section>
  );
}

function FormatterPanel() {
  const [document, setDocument] = useState<File | null>(null);
  const [cover, setCover] = useState<File | null>(null);
  const [images, setImages] = useState<File[]>([]);

  const [awardingBody, setAwardingBody] = useState("");
  const [courseName, setCourseName] = useState("");
  const [unitNumber, setUnitNumber] = useState("");
  const [unitName, setUnitName] = useState("");
  const [autoLinks, setAutoLinks] = useState(true);
  const [qaWorking, setQaWorking] = useState(false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);

  const batchMode = document?.name.toLowerCase().endsWith(".zip") ?? false;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!document || busy || qaWorking) return;

    setBusy(true);
    setError("");
    setJob(null);

    try {
      const form = new FormData();

      form.append("document", document);
      form.append("awarding_body", awardingBody);
      form.append("course_name", courseName);

      form.append("unit_number", unitNumber.trim());
      form.append("unit_name", unitName.trim());

      form.append("auto_download_links", String(autoLinks));
      form.append("qa_mode", "agent");

      if (cover) {
        form.append("cover_image", cover);
      }

      if (!batchMode) {
        images.forEach((image) => {
          form.append("images", image);
        });
      }

      const result = await apiRequest(
        batchMode
          ? "/api/v1/formatter/batch"
          : "/api/v1/formatter/format",
        {
          method: "POST",
          body: form,
        }
      );

      setJob(result);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Formatting failed."
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="panel-stack">
      <section className="hero compact">
        <div>
          <h1>SLC Formatter</h1>
          <p>
            Format Word documents, check the results, and export PDFs.
            Edit individual chapters in a ZIP batch.
          </p>
        </div>
      </section>

      <div className="two-column">
        <section className="card">
          <div className="section-heading">

            <div>
              <h3>Document details</h3>
              <p>Used on the formatted cover page.</p>
            </div>
          </div>

          <label className="input-label">
            Awarding Body
            <input
              value={awardingBody}
              onChange={(event) => setAwardingBody(event.target.value)}
            />
          </label>

          <label className="input-label">
            Course Name / Centre Text
            <input
              value={courseName}
              onChange={(event) => setCourseName(event.target.value)}
            />
          </label>

          <label className="input-label">
            Unit number
            <input
              value={unitNumber}
              onChange={(event) => setUnitNumber(event.target.value)}
              placeholder="01"
            />
          </label>

          <label className="input-label">
            Unit name
            <input
              value={unitName}
              onChange={(event) => setUnitName(event.target.value)}
            />
          </label>
          <small>
            Leave the unit fields blank to use details found in the document.
            {batchMode && " Entered values apply to every formatted cover in the ZIP."}
          </small>
        </section>

        <section className="card">
          <div className="section-heading">

            <div>
              <h3>Source document</h3>
              <p>Upload one Word document or a ZIP of chapters.</p>
            </div>
          </div>

          <FileField
            label="Source DOCX / ZIP"
            accept=".docx,.zip"
            onChange={(files) => {
              if (busy || qaWorking) return;
              const next = files[0] || null;
              setDocument(next);
              setJob(null);
              setError("");

              if (next?.name.toLowerCase().endsWith(".zip")) {
                setImages([]);
              }
            }}
            help={document?.name || "DOCX or ZIP"}
          />

          <FileField
            label="Cover image (optional)"
            accept=".jpg,.jpeg,.png"
            onChange={(files) => setCover(files[0] || null)}
            help={cover?.name || "JPG or PNG"}
          />
        </section>
      </div>

      <section className="card">
        <div className="section-heading">

          <div>
            <h3>Images</h3>
            <p>
              Images from named or unnamed photo links are inserted automatically.
              Numbered manual image uploads still take priority.
            </p>
          </div>
        </div>

        <label className="toggle-row">
          <input
            type="checkbox"
            checked={autoLinks}
            onChange={(event) => setAutoLinks(event.target.checked)}
          />

          <span>
            <strong>Automatically retrieve linked images</strong>
            <small>
              No IMAGE1 numbering needed: supports linked image files, recognised
              photo pages, and configured Magnific / Freepik links.
            </small>
          </span>
        </label>

        {!batchMode ? (
          <>
            <FileField
              label="Manual images / image ZIP (optional)"
              accept=".jpg,.jpeg,.png,.webp,.zip"
              multiple
              onChange={setImages}
              help={
                images.length
                  ? `${images.length} file(s) selected`
                  : "Drag images or ZIP here as a fallback or override"
              }
            />

            {images.length > 0 && (
              <div className="file-list">
                {images.map((file) => (
                  <span key={`${file.name}-${file.size}`}>{file.name}</span>
                ))}
              </div>
            )}
          </>
        ) : (
          <small>
            ZIP batch mode retrieves linked images separately for each DOCX.
            Manual image overrides remain available in single-DOCX mode.
          </small>
        )}
      </section>

      {error && <div className="error-box">{error}</div>}

      <button
        className="button primary large"
        disabled={!document || busy || qaWorking}
        type="submit"
      >
        {busy
          ? batchMode
            ? "Formatting batch…"
            : "Formatting…"
          : batchMode
          ? "Format ZIP batch"
          : "Format document"}
      </button>

      {job && (
        <FormatterQualityPanel
          job={job}
          batch={batchMode}
          locked={busy}
          onWorking={setQaWorking}
          onRevision={setJob}
        />
      )}
    </form>
  );
}

/* -------------------------------------------------------
   WORD TO PDF
------------------------------------------------------- */

/* -------------------------------------------------------
   IMAGE FINDER, SEARCH GUIDES AND COURSE COVERS
------------------------------------------------------- */

type CourseImageCandidate = {
  id: number;
  chapter_index: number;
  chapter: string;
  heading: string;
  search: string;
  intended_scene?: string;
  source: string;
  source_url?: string;
  licence?: string;
  author?: string;
  reused?: boolean;
  preview_url: string;
  relevance_score?: number | null;
  relevance_reason?: string;
  verification_method?: "metadata" | "visual" | "not_checked";
  course_domain?: string | null;
};

type ZipChapterProgress = {
  index: number;
  name: string;
  path: string;
  eligible: number;
  planned: number;
  searched: number;
  found: number;
};

const IMAGE_REVIEW_SESSION_KEY = "slc-image-review-job";
const IMAGE_REVIEW_SELECTION_KEY = "slc-image-review-selection";

function CourseImagesPanel() {
  const [file, setFile] = useState<File | null>(null);
  const [coverFile, setCoverFile] = useState<File | null>(null);
  const [courseName, setCourseName] = useState("");
  const [mode, setMode] = useState<"guides" | "insert">("insert");
  const [imageSource, setImageSource] = useState<"mixed" | "free" | "pexels" | "pixabay" | "openverse" | "freepik">("mixed");
  const [reuseExisting, setReuseExisting] = useState(true);
  const [imagesPerChapter, setImagesPerChapter] = useState(2);
  const [allowFreepik, setAllowFreepik] = useState(false);
  const [useOpenrouter, setUseOpenrouter] = useState(false);
  const [relevanceMode, setRelevanceMode] = useState<"strict" | "balanced">("strict");
  const [verifyImages, setVerifyImages] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);
  const [reviewJob, setReviewJob] = useState<JobResponse | null>(null);
  const [selectedImages, setSelectedImages] = useState<number[]>([]);
  const [replacementQueries, setReplacementQueries] = useState<Record<number, string>>({});
  const [replacingImage, setReplacingImage] = useState<number | null>(null);
  const [expandedChapter, setExpandedChapter] = useState<number | null>(0);

  // The review bundle lives in backend storage; only its opaque job ID and
  // image selection are kept in this browser tab to recover after refresh.
  useEffect(() => {
    let active = true;
    const storedId = sessionStorage.getItem(IMAGE_REVIEW_SESSION_KEY);
    if (storedId) {
      apiRequest(`/api/v1/course-images/reviews/${encodeURIComponent(storedId)}`, { method: "GET" })
        .then((saved: JobResponse) => {
          if (!active) return;
          // Do not let earlier v29 reviews silently bypass the new relevance
          // checks after an updated frontend is deployed.
          if (!saved.details?.relevance_mode) {
            sessionStorage.removeItem(IMAGE_REVIEW_SESSION_KEY);
            sessionStorage.removeItem(IMAGE_REVIEW_SELECTION_KEY);
            setError("An older image review was found. Start a new search to apply the subject-lock checks.");
            return;
          }
          setReviewJob(saved);
          try {
            const selected = JSON.parse(sessionStorage.getItem(IMAGE_REVIEW_SELECTION_KEY) || "[]");
            if (Array.isArray(selected)) {
              const valid = new Set((saved.details?.previews || []).map((item: CourseImageCandidate) => item.id));
              setSelectedImages(selected.filter((id): id is number => typeof id === "number" && valid.has(id)));
            }
          } catch { setSelectedImages([]); }
        })
        .catch(() => {
          if (!active) return;
          sessionStorage.removeItem(IMAGE_REVIEW_SESSION_KEY);
          sessionStorage.removeItem(IMAGE_REVIEW_SELECTION_KEY);
        });
    }
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (reviewJob) {
      sessionStorage.setItem(IMAGE_REVIEW_SESSION_KEY, reviewJob.id);
      sessionStorage.setItem(IMAGE_REVIEW_SELECTION_KEY, JSON.stringify(selectedImages));
    }
  }, [reviewJob, selectedImages]);

  const imageSources = [
    { value: "mixed", label: "Free first, optional Freepik fallback", info: "Saved photos → Pexels → Pixabay → Openverse; paid stock only if you enable it below" },
    { value: "free", label: "Free sources only", info: "Never request Freepik photos or credits" },
    { value: "pexels", label: "Pexels only", info: "Free Pexels stock photographs" },
    { value: "pixabay", label: "Pixabay only", info: "Free Pixabay stock photographs" },
    { value: "openverse", label: "Openverse only", info: "CC0 and public-domain photos from Wikimedia and StockSnap" },
    { value: "freepik", label: "Freepik stock only", info: "Freepik API stock downloads may incur charges" },
  ] as const;

  const candidates: CourseImageCandidate[] = Array.isArray(reviewJob?.details?.previews)
    ? reviewJob!.details!.previews
    : [];
  const chapterProgress: ZipChapterProgress[] = Array.isArray(reviewJob?.details?.chapter_progress)
    ? reviewJob!.details!.chapter_progress
    : [];
  const isZipReview = (reviewJob?.original_filename || file?.name || "").toLowerCase().endsWith(".zip");

  function resetResults() {
    setJob(null);
    setReviewJob(null);
    setSelectedImages([]);
    setReplacementQueries({});
    setError("");
    sessionStorage.removeItem(IMAGE_REVIEW_SESSION_KEY);
    sessionStorage.removeItem(IMAGE_REVIEW_SELECTION_KEY);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy || reviewJob || job) return;
    setBusy(true);
    setError("");
    setJob(null);
    setReviewJob(null);
    try {
      const form = new FormData();
      form.append("document", file);
      form.append("course_name", courseName);
      form.append("mode", mode);
      form.append("image_source", imageSource);
      form.append("reuse_existing", String(reuseExisting));
      form.append("allow_freepik", String(allowFreepik && (imageSource === "mixed" || imageSource === "freepik")));
      form.append("generate_missing", "false");
      form.append("use_openrouter", String(useOpenrouter));
      form.append("images_per_chapter", String(imagesPerChapter));
      form.append("relevance_mode", relevanceMode);
      form.append("verify_images", String(verifyImages));
      if (mode === "guides" && coverFile) form.append("cover_image", coverFile);
      if (mode === "insert") {
        const result: JobResponse = await apiRequest("/api/v1/course-images/review", {
          method: "POST", body: form,
        });
        // No automatic approval: course relevance must be confirmed visually.
        setSelectedImages([]);
        setReplacementQueries({});
        setReviewJob(result);
        setExpandedChapter(0);
      } else {
        const result = await apiRequest("/api/v1/course-images/prepare", {
          method: "POST", body: form,
        });
        setJob(result);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Image preparation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function insertReviewedImages() {
    if (!reviewJob || busy || replacingImage !== null) return;
    setBusy(true);
    setError("");
    try {
      const result = await apiRequest(`/api/v1/course-images/reviews/${reviewJob.id}/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ selected_ids: selectedImages }),
      });
      setJob(result);
      setReviewJob(null);
      sessionStorage.removeItem(IMAGE_REVIEW_SESSION_KEY);
      sessionStorage.removeItem(IMAGE_REVIEW_SELECTION_KEY);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Image insertion failed.");
    } finally {
      setBusy(false);
    }
  }

  async function findNextImageBatch() {
    if (!reviewJob || busy || replacingImage !== null || !reviewJob.details?.has_more) return;
    setBusy(true);
    setError("");
    try {
      const result: JobResponse = await apiRequest(`/api/v1/course-images/reviews/${reviewJob.id}/continue`, {
        method: "POST",
      });
      // The IDs of existing candidates never change, so explicit approvals remain.
      setReviewJob(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not continue the image search.");
    } finally {
      setBusy(false);
    }
  }

  function selectChapterImages(chapterIndex: number, approve: boolean) {
    const ids = candidates.filter((image) => image.chapter_index === chapterIndex).map((image) => image.id);
    setSelectedImages((current) => approve
      ? Array.from(new Set([...current, ...ids]))
      : current.filter((id) => !ids.includes(id)));
  }

  async function findFreeReplacement(image: CourseImageCandidate) {
    if (!reviewJob || busy || replacingImage !== null) return;
    const search = (replacementQueries[image.id] ?? image.search).trim();
    if (search.length < 3 || search.length > 110) {
      setError("Use a short, descriptive search phrase (3–110 characters).");
      return;
    }
    setReplacingImage(image.id);
    setError("");
    try {
      const result: JobResponse = await apiRequest(`/api/v1/course-images/reviews/${reviewJob.id}/replace`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image_id: image.id, search }),
      });
      setReviewJob(result);
      setReplacementQueries((current) => ({ ...current, [image.id]: search }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "No free alternative was available.");
    } finally {
      setReplacingImage(null);
    }
  }

  function renderCandidate(item: CourseImageCandidate) {
    return (
      <div className={`image-review-card ${selectedImages.includes(item.id) ? "selected" : ""}`} key={item.id}>
        <img src={apiUrl(item.preview_url)} alt={`Suggested ${item.source} photograph for ${item.heading}`} loading="lazy" />
        <span className="image-review-body">
          <label className="image-review-heading"><input type="checkbox"
            checked={selectedImages.includes(item.id)}
            disabled={busy || replacingImage !== null}
            onChange={(event) => setSelectedImages((current) => event.target.checked
              ? Array.from(new Set([...current, item.id]))
              : current.filter((id) => id !== item.id))} />
            <strong>{item.heading}</strong>
          </label>
          {!isZipReview && <small>{item.chapter}</small>}
          {item.intended_scene && <span className="image-scene-hint"><strong>Intended photograph: </strong>{item.intended_scene}</span>}
          <small><strong>Subject:</strong> {(item.course_domain || "not identified").replaceAll("_", " ")}</small>
          {item.verification_method === "visual" ? (
            <small><strong>Visual check:</strong> {typeof item.relevance_score === "number" ? `${item.relevance_score}/100 model estimate` : "checked"}. {item.relevance_reason} Always inspect the actual photograph.</small>
          ) : item.verification_method === "metadata" ? (
            <small><strong>Metadata filter:</strong> {typeof item.relevance_score === "number" ? `${item.relevance_score}/100 heuristic score` : "passed"}. This is not a visual check. {item.relevance_reason}</small>
          ) : (
            <small>Automatic visual checking not recorded for this candidate; inspect carefully before approving.</small>
          )}
          <small><strong>Stock search:</strong> {item.search}</small>
          <small><b>{item.reused ? "Library reuse" : item.source}</b> · {item.licence || "See provider licence"}</small>
          {item.author && <small>Photo: {item.author}</small>}
          {item.source_url?.startsWith("https://") && <a href={item.source_url} target="_blank" rel="noopener noreferrer">View source and licence</a>}
          <span className="image-replace-controls">
            <input aria-label={`Free photo search for ${item.heading}`}
              value={replacementQueries[item.id] ?? item.search}
              maxLength={110}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); findFreeReplacement(item); } }}
              onChange={(event) => setReplacementQueries((current) => ({ ...current, [item.id]: event.target.value }))} />
            <button type="button" className="button secondary small"
              disabled={busy || replacingImage !== null || (reviewJob?.details?.free_replacements_used ?? 0) >= (reviewJob?.details?.max_free_replacements ?? 8)}
              onClick={() => findFreeReplacement(item)}>
              {replacingImage === item.id ? "Searching…" : "Find free alternative"}
            </button>
          </span>
        </span>
      </div>
    );
  }

  const details = job?.details;
  const isSingleDocx = (file?.name || job?.original_filename || reviewJob?.original_filename || "").toLowerCase().endsWith(".docx");
  const isWordOutput = job?.output_filename?.toLowerCase().endsWith(".docx") ?? false;
  return (
    <form className="panel-stack" onSubmit={submit}>
      <section className="hero compact">
        <div>
          <h1>Find &amp; Add Images</h1>
          <p>Find authentic photographs using the course title, the individual heading and the chapter's teaching context. Approve each match before inserting; existing Word content stays unchanged.</p>
        </div>
      </section>
      <div className="two-column">
        <section className="card">
          <div className="section-heading"><div><h3>Upload documents</h3>
            <p>Upload one Word document or a course ZIP. ZIP downloads keep the original chapter filenames, folders and other course assets.</p></div>
          </div>
          <FileField
            label="Course DOCX / ZIP" accept=".docx,.zip"
            onChange={(files) => { setFile(files[0] || null); resetResults(); }}
            help={file?.name || "Choose a .docx file or a .zip containing Word chapters"}
          />
          {file?.name.toLowerCase().endsWith(".zip") && mode === "insert" && (
            <label className="input-label">
              Target images per chapter
              <select value={imagesPerChapter} onChange={(event) => { setImagesPerChapter(Number(event.target.value)); resetResults(); }}>
                <option value={1}>1 image per chapter</option>
                <option value={2}>2 images per chapter (recommended)</option>
                <option value={3}>3 images per chapter</option>
                <option value={4}>4 images per chapter</option>
                <option value={5}>5 images per chapter</option>
              </select>
              <small>Spread image suggestions across the teaching content of each Word file. Larger ZIPs are searched in resumable batches.</small>
            </label>
          )}
          <label className="input-label">
            Course / Module Title (strongly recommended for accurate matches)
            <input value={courseName} placeholder="Enter the exact course title, e.g. HR and Payroll Management for the UK"
              onChange={(event) => { setCourseName(event.target.value); resetResults(); }} />
            <small>Enter the real course name: it sets the subject and professional setting for every image. If left blank, the app uses chapter filenames and Word content.</small>
          </label>
          {mode === "guides" && (
            <FileField label="Existing cover image (optional)" accept=".png,.jpg,.jpeg,.webp"
              onChange={(files) => { setCoverFile(files[0] || null); resetResults(); }}
              help={coverFile?.name || "Reuse or colour-correct an existing cover image"} />
          )}
        </section>
        <section className="card">
          <div className="section-heading"><div><h3>Image source and savings</h3>
            <p>Search visual situations rather than abstract heading keywords. Use free photos first; AI image generation is disabled.</p></div>
          </div>
          <label className="toggle-row">
            <input type="radio" name="image-mode" value="insert" checked={mode === "insert"}
              onChange={() => { setMode("insert"); resetResults(); }} />
            <span><strong>Add images to my Word document</strong>
              <small>Keep all existing Word paragraphs and headings.</small></span>
          </label>
          <label className="toggle-row">
            <input type="radio" name="image-mode" value="guides" checked={mode === "guides"}
              onChange={() => { setMode("guides"); resetResults(); }} />
            <span><strong>Search guides and covers</strong>
              <small>Create a guide without modifying the original document.</small></span>
          </label>
          <fieldset className="image-source-fieldset">
            <legend>Image source</legend>
            <div className="image-source-options">
              {imageSources.map((source) => (
                <label className={`image-source-option ${imageSource === source.value ? "selected" : ""}`} key={source.value}>
                  <input type="radio" name="image-source" value={source.value}
                    checked={imageSource === source.value}
                    onChange={() => { setImageSource(source.value); setAllowFreepik(source.value === "freepik"); resetResults(); }} />
                  <span><strong>{source.label}</strong><small>{source.info}</small></span>
                </label>
              ))}
            </div>
          </fieldset>
          {(imageSource === "mixed" || imageSource === "freepik") && (
            <label className="toggle-row">
              <input type="checkbox" checked={allowFreepik}
                onChange={(event) => { setAllowFreepik(event.target.checked); resetResults(); }} />
              <span><strong>Allow paid Freepik stock fallback</strong>
                <small>Off by default. If enabled, backend caps attempted searches and stock downloads. This never generates AI images.</small></span>
            </label>
          )}
          <label className="toggle-row">
            <input type="checkbox" checked={reuseExisting}
              onChange={(event) => { setReuseExisting(event.target.checked); resetResults(); }} />
            <span><strong>Reuse images from the saved library</strong>
              <small>Previously approved photos can be reused after an optional visual check. Without AI vision, older library photos are skipped because their metadata cannot prove the course subject.</small></span>
          </label>
          {mode === "insert" && (
            <label className="toggle-row">
              <input type="checkbox" checked readOnly disabled />
              <span><strong>Review and approve before inserting (required)</strong>
                <small>Required for DOCX and ZIP: no unchecked photograph will be inserted. Original document content is preserved.</small></span>
            </label>
          )}
          {mode === "insert" && (
            <fieldset className="image-source-fieldset">
              <legend>Course relevance protection</legend>
              <label className="toggle-row">
                <input type="radio" name="relevance-mode" checked={relevanceMode === "strict"}
                  onChange={() => { setRelevanceMode("strict"); resetResults(); }} />
                <span><strong>Strict (recommended)</strong>
                  <small>Keep the course discipline locked; skip generic or uncertain matches even if fewer images are found.</small></span>
              </label>
              <label className="toggle-row">
                <input type="radio" name="relevance-mode" checked={relevanceMode === "balanced"}
                  onChange={() => { setRelevanceMode("balanced"); resetResults(); }} />
                <span><strong>Balanced</strong>
                  <small>Accept a wider set of relevant metadata matches; healthcare images still need healthcare evidence.</small></span>
              </label>
              <label className="toggle-row">
                <input type="checkbox" checked={verifyImages}
                  onChange={(event) => { setVerifyImages(event.target.checked); resetResults(); }} />
                <span><strong>Verify the actual photograph using AI vision (optional)</strong>
                  <small>Requires OPENROUTER_API_KEY and a vision-capable OPENROUTER_VISION_MODEL on Railway. Sends public stock-image previews to OpenRouter; may incur API charges. If verification fails or is uncertain, the image is skipped.</small></span>
              </label>
              <p className="image-cost-notice">Without AI vision, only photograph descriptions and tags can be checked automatically. Human review is still essential. Missing subject evidence means no image, not a business-management filler.</p>
            </fieldset>
          )}
          <label className="toggle-row">
            <input type="checkbox" checked={useOpenrouter}
              onChange={(event) => { setUseOpenrouter(event.target.checked); resetResults(); }} />
            <span><strong>Improve search queries with OpenRouter (optional)</strong>
              <small>Optional ChatGPT-style reading of course, chapter, heading and supporting text to improve search phrases. Requires OPENROUTER_API_KEY; may incur low text API charges. Does not generate photographs.</small></span>
          </label>
          {imageSource === "mixed" && (
            <p className="image-cost-notice">
              {allowFreepik
                ? "Freepik stock fallback is enabled. It may consume provider credits even if a result is rejected. Review images before inserting."
                : "Credit-safe mode: Mixed currently uses free sources and the image library only. No Freepik image generation or stock API calls will be made."}
            </p>
          )}
        </section>
      </div>
      {error && <div className="error-box" role="alert">{error}</div>}
      {!reviewJob && (
        <button type="submit" className="button primary large" disabled={!file || busy}>
          {busy ? "Searching image sources…" : mode === "guides" ? "Create search guides" : "Find relevant images and review"}
        </button>
      )}
      {reviewJob && !job && (
        <section className="card image-review-section">
          <div className="section-heading"><div><h3>Review your suggested images</h3>
              <p>Review photographs by chapter, approve only relevant matches and search further batches when needed. Confirmation never calls stock providers again.</p></div>
          </div>
          <div className="image-summary-grid">
            <div><strong>{candidates.length}</strong><span>Photos found</span></div>
            <div><strong>{reviewJob.details?.eligible_headings ?? 0}</strong><span>Eligible headings</span></div>
            <div><strong>{reviewJob.details?.planned_image_positions ?? 0}</strong><span>Planned image positions</span></div>
            <div><strong>{reviewJob.details?.image_library_hits ?? 0}</strong><span>Library reuses</span></div>
            <div><strong>{reviewJob.details?.freepik_search_attempts ?? 0}</strong><span>Freepik lookup attempts</span></div>
            <div><strong>{reviewJob.details?.stock_lookups_attempted ?? 0}</strong><span>Stock-photo searches</span></div>
            <div><strong>0</strong><span>AI image generations</span></div>
            <div><strong>{reviewJob.details?.relevance_rejections ?? 0}</strong><span>Off-topic results rejected</span></div>
            <div><strong>{reviewJob.details?.vision_checks ?? 0}</strong><span>Visual checks performed</span></div>
          </div>
          <p className="image-cost-notice">
            Subject lock: <strong>{String(reviewJob.details?.course_domain || "per chapter").replaceAll("_", " ")}</strong>
            {" · "}Relevance: <strong>{reviewJob.details?.relevance_mode === "strict" ? "Strict" : "Balanced"}</strong>
            {" · "}Pixel verification: <strong>{reviewJob.details?.verify_images ? "Enabled" : "Off (metadata only)"}</strong>
            . Scores are estimates, not guarantees; approve only images that clearly match the course.
          </p>
          {reviewJob.details?.providers_configured && (
            <p className="image-cost-notice">
              Free photo APIs available on Railway: {reviewJob.details.providers_configured.pexels ? "Pexels ✓" : "Pexels not configured"} · {reviewJob.details.providers_configured.pixabay ? "Pixabay ✓" : "Pixabay not configured"} · {reviewJob.details.providers_configured.openverse ? "Openverse ✓" : "Openverse disabled"}.
              {reviewJob.details?.provider_attempts && <> Search attempts: {Object.entries(reviewJob.details.provider_attempts).map(([name, count]) => `${name}: ${count}`).join(" · ")}.</>}
            </p>
          )}
          {isZipReview && (
            <div className="zip-batch-overview">
              <strong>ZIP batch · {chapterProgress.length} Word chapters</strong>
              <span>{reviewJob.details?.stock_lookups_attempted ?? 0} of {reviewJob.details?.planned_image_positions ?? 0} planned heading searches completed</span>
              <span>{reviewJob.details?.remaining_positions ?? 0} positions remaining · {reviewJob.details?.batch_count ?? 1} search batch(es)</span>
              <div className="zip-batch-progress" role="progressbar"
                aria-valuemin={0} aria-valuemax={reviewJob.details?.planned_image_positions || 1}
                aria-valuenow={(reviewJob.details?.planned_image_positions || 0) - (reviewJob.details?.remaining_positions || 0)}>
                <div style={{ width: `${reviewJob.details?.planned_image_positions ? 100 * ((reviewJob.details.planned_image_positions - (reviewJob.details.remaining_positions || 0)) / reviewJob.details.planned_image_positions) : 100}%` }} />
              </div>
              <small>Images are distributed across chapters. Each chapter may have fewer results if providers cannot find suitable photos.</small>
            </div>
          )}
          {reviewJob.details?.has_more && (
            <div className="zip-batch-actions">
              <p>Some chapters still have unsearched image positions. You can continue in another capped batch without losing your current approvals or repeating earlier searches.</p>
              <button type="button" className="button secondary" onClick={findNextImageBatch}
                disabled={busy || replacingImage !== null}>
                {busy ? "Searching next batch…" : `Find next batch (${reviewJob.details.remaining_positions} remaining)`}
              </button>
            </div>
          )}
          {candidates.length > 0 && (
            <div className="image-review-controls">
              <span>{selectedImages.length} of {candidates.length} selected</span>
              <button type="button" className="button secondary" disabled={busy || replacingImage !== null}
                onClick={() => setSelectedImages(candidates.map((item) => item.id))}>Select all</button>
              <button type="button" className="button secondary" disabled={busy || replacingImage !== null}
                onClick={() => setSelectedImages([])}>Deselect all</button>
            </div>
          )}
          {isZipReview && chapterProgress.length > 0 ? (
            <div className="zip-chapter-list">
              {chapterProgress.map((chapter) => {
                const images = candidates.filter((item) => item.chapter_index === chapter.index);
                const approved = images.filter((image) => selectedImages.includes(image.id)).length;
                const expanded = expandedChapter === chapter.index;
                return (
                  <section className="zip-chapter" key={`${chapter.index}-${chapter.path}`}>
                    <button type="button" className="zip-chapter-toggle"
                      aria-expanded={expanded} onClick={() => setExpandedChapter(expanded ? null : chapter.index)}>
                      <span className="zip-chapter-heading">
                        <strong>{chapter.path}</strong>
                        <small>{chapter.eligible} eligible headings · {chapter.searched}/{chapter.planned} searched · {chapter.found} photos found</small>
                      </span>
                      <span className="zip-chapter-meta">{approved}/{images.length} approved <span aria-hidden="true">{expanded ? "▴" : "▾"}</span></span>
                    </button>
                    {expanded && (
                      <div className="zip-chapter-body">
                        {images.length > 0 ? (
                          <>
                            <div className="image-review-controls">
                              <span>Review photos for this chapter only</span>
                              <button type="button" className="button secondary small" disabled={busy || replacingImage !== null}
                                onClick={() => selectChapterImages(chapter.index, true)}>Approve chapter photos</button>
                              <button type="button" className="button secondary small" disabled={busy || replacingImage !== null}
                                onClick={() => selectChapterImages(chapter.index, false)}>Clear chapter approval</button>
                            </div>
                            <div className="image-review-grid">{images.map(renderCandidate)}</div>
                          </>
                        ) : <p className="zip-chapter-empty">{chapter.searched < chapter.planned
                          ? "This chapter is waiting for a future search batch."
                          : "No suitable photos were returned for this chapter. The Word file will be preserved unchanged."}</p>}
                      </div>
                    )}
                  </section>
                );
              })}
            </div>
          ) : candidates.length > 0 ? (
            <div className="image-review-grid">{candidates.map(renderCandidate)}</div>
          ) : <p className="image-cost-notice">No photographs were retrieved from the completed searches. Try a specific course title and use the suggested search links below. Your Word documents are unchanged.</p>}
          {Array.isArray(reviewJob.details?.missing_images) && reviewJob.details.missing_images.length > 0 && (
            <details className="image-result-warnings" open={candidates.length === 0}>
              <summary>Open free searches for {reviewJob.details.missing_images.length} headings without photos</summary>
              <ul>{reviewJob.details.missing_images.map((missing: any, index: number) => (
                <li key={index}><strong>{missing.heading}</strong> ({missing.chapter}) — suggested search: <em>{missing.search}</em>. <a href={missing.pixabay_url} target="_blank" rel="noopener noreferrer">Pixabay photos</a> · <a href={missing.pexels_url} target="_blank" rel="noopener noreferrer">Pexels photos</a> · <a href={missing.stocksnap_url} target="_blank" rel="noopener noreferrer">StockSnap photos</a></li>
              ))}</ul>
            </details>
          )}
          {Array.isArray(reviewJob.details?.warnings) && reviewJob.details.warnings.length > 0 && (
            <details className="image-result-warnings"><summary>Show search notices ({reviewJob.details.warnings.length})</summary>
              <ul>{reviewJob.details.warnings.map((notice: string, index: number) => <li key={index}>{notice}</li>)}</ul>
            </details>
          )}
          <div className="image-review-controls">
            <button type="button" className="button primary large" onClick={insertReviewedImages} disabled={busy || replacingImage !== null}>
              {busy ? "Adding selected images…" : `Insert ${selectedImages.length} selected image${selectedImages.length === 1 ? "" : "s"} and download`}
            </button>
            <button type="button" className="button secondary" onClick={resetResults} disabled={busy}>Start again</button>
          </div>
        </section>
      )}
      {job && (
        <>
          <JobResult job={job}
            title={mode === "guides" ? "Image guides ready" : "Your updated Word document is ready"}
            downloadLabel={mode === "guides" ? "Download guides ZIP" : isWordOutput ? "Download Word document" : "Download edited Word ZIP"} />
          <p className="image-completion-note">
            {mode === "insert"
              ? `${details?.photos_inserted ?? 0} image(s) embedded in ${details?.documents_with_images ?? 0} Word document(s). ${isSingleDocx ? "Download the DOCX above." : "Download the ZIP with the original course folders, filenames and an image insertion report."}`
              : `${details?.guides_created ?? 0} guide(s) created.`}
          </p>
          {mode === "insert" && (
            <div className="image-summary-grid">
              <div><strong>{details?.documents_unchanged ?? 0}</strong><span>Unchanged Word files</span></div>
              <div><strong>{details?.documents_failed ?? 0}</strong><span>Chapter insertion failures</span></div>
              <div><strong>{details?.image_library_hits ?? 0}</strong><span>Reused from library</span></div>
              <div><strong>{details?.freepik_stock_downloads ?? 0}</strong><span>Freepik stock downloads</span></div>
              <div><strong>{details?.freepik_search_attempts ?? 0}</strong><span>Freepik lookup attempts</span></div>
              <div><strong>{details?.generation_attempts ?? 0}</strong><span>AI image generations</span></div>
            </div>
          )}
          {Array.isArray(details?.image_sources) && details.image_sources.length > 0 && (
            <details className="image-result-warnings"><summary>Show image sources and licence information</summary>
              <ul>{details.image_sources.map((item: any, i: number) => <li key={i}>{item.heading}: {item.provider} ({item.licence || "licence not specified"}) {item.author ? `by ${item.author}` : ""} {item.source_url && <a href={item.source_url} target="_blank" rel="noopener noreferrer">Source</a>}</li>)}</ul>
            </details>
          )}
          {Array.isArray(details?.warnings) && details.warnings.length > 0 && (
            <details className="image-result-warnings">
              <summary>Show {details.warnings.length} processing notice(s)</summary>
              <ul>{details.warnings.map((message: string, i: number) => <li key={i}>{message}</li>)}</ul>
            </details>
          )}
        </>
      )}
    </form>
  );
}

function GelFormatterPanel() {
  const [file, setFile] = useState<File | null>(null);
  const batchMode = file?.name.toLowerCase().endsWith(".zip") ?? false;
  const [courseName, setCourseName] = useState("");
  const [unitNumber, setUnitNumber] = useState("");
  const [unitTitle, setUnitTitle] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);
  const [pdfJob, setPdfJob] = useState<JobResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [pdfBusy, setPdfBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || busy) return;
    setBusy(true);
    setError("");
    setJob(null);
    setPdfJob(null);
    try {
      const form = new FormData();
      form.append("document", file);
      form.append("course_name", courseName.trim());
      form.append("unit_number", unitNumber.trim());
      form.append("unit_title", unitTitle.trim());
      setJob(await apiRequest("/api/v1/gel-formatter/format", { method: "POST", body: form }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "GEL formatting failed.");
    } finally {
      setBusy(false);
    }
  }

  async function createPdf() {
    if (!job || pdfBusy) return;
    setPdfBusy(true);
    setError("");
    try {
      setPdfJob(await apiRequest(`/api/v1/jobs/${job.id}/convert-to-pdf`, { method: "POST" }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "PDF export failed.");
    } finally {
      setPdfBusy(false);
    }
  }

  return <form onSubmit={submit} className="panel-stack">
    <section className="hero compact"><div><h1>GEL Formatter</h1><p>Apply dark-blue accents and Global Edulink branding while preserving the uploaded document’s body layout and wording.</p></div></section>
    <section className="card"><div className="section-heading"><div><h3>Upload Word document or ZIP</h3><p>Existing page size, margins, body typography and spacing are retained.</p></div></div>
      <FileField label="Source DOCX or ZIP" accept=".docx,.zip" onChange={files => { setFile(files[0] || null); setJob(null); setPdfJob(null); setError(""); }} help={file?.name || "One DOCX or a ZIP of DOCX files"} />
    </section>
    <section className="card"><div className="section-heading"><div><h3>Cover text</h3><p>Enter all three fields to replace the existing cover title. Leave them blank to keep it. The course name appears first; the unit number and title appear together below it.{batchMode ? " For a ZIP, the same cover text is applied to every formatted DOCX; skipped assignment files are left unchanged." : ""}</p></div></div>
      <label className="input-label">Course name<input value={courseName} onChange={event => { setCourseName(event.target.value); setJob(null); setPdfJob(null); }} placeholder="Level 3 Award in Strategies for Supporting Children and Families with SEND" /></label>
      <div className="two-column">
        <label className="input-label">Unit number<input value={unitNumber} onChange={event => { setUnitNumber(event.target.value); setJob(null); setPdfJob(null); }} placeholder="01" /></label>
        <label className="input-label">Unit title<input value={unitTitle} onChange={event => { setUnitTitle(event.target.value); setJob(null); setPdfJob(null); }} placeholder="Applying the Graduated Approach to Early Years SEND Support" /></label>
      </div>
    </section>
    {error && <div className="error-box" role="alert">{error}</div>}
    <button className="button primary large" type="submit" disabled={!file || busy || (!!(courseName.trim() || unitNumber.trim() || unitTitle.trim()) && !(courseName.trim() && unitNumber.trim() && unitTitle.trim()))}>{busy ? "Formatting…" : batchMode ? "Format Word ZIP" : "Format Word document"}</button>
    {job && <><JobResult job={job} title={batchMode ? "GEL-formatted Word ZIP ready" : "GEL-formatted Word document ready"} downloadLabel={batchMode ? "Download Word ZIP" : "Download Word document"} showValidationReport={false} />
      <section className="card compact-card"><p>{batchMode ? `${job.details?.formatted ?? 0} document(s) formatted; ${job.details?.skipped ?? 0} skipped; ${job.details?.failed ?? 0} failed. ` : ""}{job.details?.footer_replacements ?? 0} footer name replacement(s). Other document text is unchanged.</p>
        {batchMode && Array.isArray(job.details?.failures) && job.details.failures.length > 0 && <div className="qa-notice" role="alert"><strong>Documents not formatted</strong><ul>{job.details.failures.map((failure: { filename: string; reason: string }, index: number) => <li key={index}>{failure.filename}: {failure.reason}</li>)}</ul></div>}
        <button className="button secondary" type="button" onClick={createPdf} disabled={pdfBusy}>{pdfBusy ? "Exporting PDF…" : batchMode ? "Export PDF ZIP" : "Export PDF"}</button>
      </section></>}
    {pdfJob && <JobResult job={pdfJob} title={batchMode ? "GEL-formatted PDF ZIP ready" : "GEL-formatted PDF ready"} downloadLabel={batchMode ? "Download PDF ZIP" : "Download PDF"} showValidationReport={false} />}
  </form>;
}

function WordPdfPanel() {
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();

    if (!files.length) return;

    setBusy(true);
    setError("");
    setJob(null);

    try {
      const form = new FormData();

      files.forEach((file) => {
        form.append("files", file);
      });

      const result = await apiRequest(
        "/api/v1/word-to-pdf",
        {
          method: "POST",
          body: form,
        }
      );

      setJob(result);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Conversion failed."
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className="panel-stack"
    >
      <section className="hero compact">
        <div>

          <h1>Word → PDF</h1>

          <p>
            Convert assignment briefs,
            written-assignment templates, or an entire ZIP
            without running the formatter.
          </p>
        </div>
      </section>

      <section className="card">
        <div className="section-heading">

          <div>
            <h3>Upload Word files</h3>

            <p>
              Drag multiple DOCX files or ZIP packages into
              the area below.
            </p>
          </div>
        </div>

        <FileField
          label="DOCX / ZIP"
          accept=".docx,.zip"
          multiple
          onChange={setFiles}
          help={
            files.length
              ? `${files.length} file(s) selected`
              : "DOCX and ZIP files supported"
          }
        />

        {files.length > 0 && (
          <div className="file-list">
            {files.map((file) => (
              <span key={`${file.name}-${file.size}`}>
                {file.name}
              </span>
            ))}
          </div>
        )}
      </section>

      {error && (
        <div className="error-box">{error}</div>
      )}

      <button
        className="button primary large"
        disabled={!files.length || busy}
        type="submit"
      >
        {busy ? "Converting…" : "Convert to PDF"}
      </button>

      {job && (
        <>
          <JobResult
            job={job}
            title={`${
              job.details?.converted_documents || 1
            } PDF file(s) ready`}
          />

          {job.details?.garamond_exact && (
            <section className="card compact-card">
              <h3>PDF font rendering</h3>
              <p>
                Exact <strong>Garamond</strong> is available on the conversion server.
                LibreOffice may lay out some documents differently from Microsoft Word.
              </p>
            </section>
          )}
        </>
      )}
    </form>
  );
}

/* -------------------------------------------------------
   PDF EDITOR
------------------------------------------------------- */

function PdfEditorPanel() {
  const [file, setFile] = useState<File | null>(null);
  const [pageCount, setPageCount] = useState(0);

  const [selected, setSelected] = useState<Set<number>>(
    new Set()
  );

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);

  const remaining = useMemo(
    () => Math.max(0, pageCount - selected.size),
    [pageCount, selected]
  );

  async function choosePdf(files: File[]) {
    const next = files[0] || null;

    setFile(next);
    setPageCount(0);
    setSelected(new Set());
    setJob(null);
    setError("");

    if (!next) return;

    try {
      const form = new FormData();

      form.append("file", next);

      const data = await apiRequest(
        "/api/v1/pdf/page-count",
        {
          method: "POST",
          body: form,
        }
      );

      setPageCount(data.pages);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "The PDF could not be read."
      );
    }
  }

  function togglePage(page: number) {
    setSelected((current) => {
      const next = new Set(current);

      if (next.has(page)) {
        next.delete(page);
      } else {
        next.add(page);
      }

      return next;
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();

    if (!file || !selected.size) return;

    setBusy(true);
    setError("");
    setJob(null);

    try {
      const form = new FormData();

      form.append("file", file);

      form.append(
        "pages",
        Array.from(selected)
          .sort((a, b) => a - b)
          .join(",")
      );

      const result = await apiRequest(
        "/api/v1/pdf/remove-pages",
        {
          method: "POST",
          body: form,
        }
      );

      setJob(result);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "PDF editing failed."
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className="panel-stack"
    >
      <section className="hero compact">
        <div>

          <h1>PDF Page Editor</h1>

          <p>
            Remove selected pages from a PDF and download a
            clean revised copy.
          </p>
        </div>
      </section>

      <section className="card">
        <div className="section-heading">

          <div>
            <h3>Choose PDF</h3>

            <p>
              Drag and drop a PDF below. The original file is
              never changed.
            </p>
          </div>
        </div>

        <FileField
          label="PDF file"
          accept=".pdf"
          onChange={choosePdf}
          help={
            file?.name ||
            "PDF only"
          }
        />
      </section>

      {pageCount > 0 && (
        <section className="card">
          <div className="summary-row">
            <div>
              <span>Total pages</span>
              <strong>{pageCount}</strong>
            </div>

            <div>
              <span>Selected</span>
              <strong>{selected.size}</strong>
            </div>

            <div>
              <span>Remaining</span>
              <strong>{remaining}</strong>
            </div>
          </div>

          <h3>Select pages to remove</h3>

          <div className="page-grid">
            {Array.from(
              { length: pageCount },
              (_, index) => index + 1
            ).map((page) => (
              <button
                type="button"
                onClick={() => togglePage(page)}
                className={
                  selected.has(page)
                    ? "page-chip selected"
                    : "page-chip"
                }
                key={page}
              >
                {page}
              </button>
            ))}
          </div>
        </section>
      )}

      {error && (
        <div className="error-box">{error}</div>
      )}

      <button
        className="button primary large"
        disabled={
          !file ||
          !selected.size ||
          selected.size >= pageCount ||
          busy
        }
        type="submit"
      >
        {busy
          ? "Updating PDF…"
          : "Remove selected pages"}
      </button>

      {job && (
        <JobResult
          job={job}
          title="Updated PDF ready"
        />
      )}
    </form>
  );
}

/* -------------------------------------------------------
   PDF COVER REPLACEMENT
------------------------------------------------------- */

function PdfCoverPanel() {
  const [file, setFile] = useState<File | null>(null);
  const [cover, setCover] = useState<File | null>(null);
  const [awardingBody, setAwardingBody] = useState("");
  const [courseName, setCourseName] = useState("");
  const [unitName, setUnitName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);

  const ready =
    Boolean(file) &&
    Boolean(cover) &&
    Boolean(awardingBody.trim()) &&
    Boolean(courseName.trim()) &&
    Boolean(unitName.trim());

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || !cover || !ready) return;

    setBusy(true);
    setError("");
    setJob(null);

    try {
      const form = new FormData();
      form.append("file", file);
      form.append("cover", cover);
      form.append("awarding_body", awardingBody.trim());
      form.append("course_name", courseName.trim());
      form.append("unit_name", unitName.trim());

      const result = await apiRequest("/api/v1/pdf/replace-cover", {
        method: "POST",
        body: form,
      });

      setJob(result);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "PDF cover replacement failed."
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="panel-stack">
      <section className="hero compact">
        <div>
          <h1>Replace PDF Cover</h1>
          <p>
            Replace page 1 with a new cover image and add three text rows
            inside the lower teal/green cover band, matching the SLC cover
            style. All three use the same medium text size. Pages 2 onward are
            kept unchanged.
          </p>
        </div>
      </section>

      <section className="card">
        <div className="section-heading">
          <div>
            <h3>Choose source PDF</h3>
            <p>The uploaded original is never overwritten.</p>
          </div>
        </div>

        <FileField
          label="Source PDF"
          accept=".pdf"
          onChange={(files) => {
            setFile(files[0] || null);
            setJob(null);
            setError("");
          }}
          help={file?.name || "PDF only"}
        />
      </section>

      <section className="card">
        <div className="section-heading">
          <div>
            <h3>Choose new cover image</h3>
            <p>
              Upload the replacement cover. It is fitted to the original first
              page size. JPG, PNG, WebP and single-page PDF covers are supported.
            </p>
          </div>
        </div>

        <FileField
          label="New cover image"
          accept=".pdf,.jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
          onChange={(files) => {
            setCover(files[0] || null);
            setJob(null);
            setError("");
          }}
          help={cover?.name || "JPG, PNG, WebP or PDF"}
        />
      </section>

      <section className="card">
        <div className="section-heading">
          <div>
            <h3>Cover text</h3>
            <p>
              These are placed as three left-aligned rows inside the lower
              teal/green cover band using one shared medium font size. If needed,
              all three shrink together so the sizes stay equal.
            </p>
          </div>
        </div>

        <div className="cover-text-grid">
          <label className="input-label">
            Awarding Body Name
            <input
              value={awardingBody}
              onChange={(event) => {
                setAwardingBody(event.target.value);
                setJob(null);
                setError("");
              }}
              placeholder="e.g. Qualifi"
              required
            />
          </label>

          <label className="input-label">
            Course Name
            <input
              value={courseName}
              onChange={(event) => {
                setCourseName(event.target.value);
                setJob(null);
                setError("");
              }}
              placeholder="e.g. Level 5 Diploma in Business Management"
              required
            />
          </label>

          <label className="input-label">
            Unit Name
            <input
              value={unitName}
              onChange={(event) => {
                setUnitName(event.target.value);
                setJob(null);
                setError("");
              }}
              placeholder="e.g. Unit 3: Business Strategy"
              required
            />
          </label>
        </div>

        <p className="cover-text-note">
          Text style: left-aligned inside the teal/green band, Garamond where
          available, white, same medium size for all three rows.
        </p>
      </section>

      {error && <div className="error-box">{error}</div>}

      <button
        className="button primary large"
        disabled={!ready || busy}
        type="submit"
      >
        {busy ? "Updating cover…" : "Replace cover"}
      </button>

      {job && (
        <>
          <section className="card compact-card">
            <div className="summary-row">
              <div>
                <span>Cover replaced</span>
                <strong>{job.details?.cover_replaced ? "Yes" : "No"}</strong>
              </div>
              <div>
                <span>Text size</span>
                <strong>{job.details?.font_size ?? "—"} pt</strong>
              </div>
              <div>
                <span>Pages</span>
                <strong>{job.details?.pages ?? "—"}</strong>
              </div>
            </div>
          </section>

          <JobResult job={job} title="Updated PDF ready" />
        </>
      )}
    </form>
  );
}

function PdfCoverTextPanel() {
  const [file, setFile] = useState<File | null>(null);
  const [rows, setRows] = useState([{ find: "", replace: "" }]);
  const [footerFind, setFooterFind] = useState("");
  const [footerReplace, setFooterReplace] = useState("");
  const [footerCoverRow, setFooterCoverRow] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobResponse | null>(null);
  const matchedCoverRow = footerCoverRow === null ? null : rows[footerCoverRow];
  const effectiveFooterFind = footerFind || matchedCoverRow?.find || "";
  const effectiveFooterReplace = matchedCoverRow?.replace ?? footerReplace;

  function updateRow(index: number, key: "find" | "replace", value: string) {
    setRows(current => current.map((row, rowIndex) => rowIndex === index ? { ...row, [key]: value } : row));
    setJob(null); setError("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    const replacements = rows.filter(row => row.find.trim());
    if (footerCoverRow !== null && (!matchedCoverRow?.find.trim() || !matchedCoverRow?.replace.trim())) {
      setError("Choose a cover replacement with both existing and new text to match the footer."); return;
    }
    if (effectiveFooterReplace && !effectiveFooterFind.trim()) { setError("Enter the existing footer course name to find."); return; }
    if (!replacements.length && !effectiveFooterFind.trim()) { setError("Add cover text or a footer course name to find."); return; }
    setBusy(true); setError(""); setJob(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("replacements", JSON.stringify(replacements));
      form.append("footer_find", effectiveFooterFind);
      form.append("footer_replace", effectiveFooterReplace);
      const result = await apiRequest("/api/v1/pdf/replace-cover-text", { method: "POST", body: form });
      setJob(result);
    } catch (err) { setError(err instanceof Error ? err.message : "PDF cover text replacement failed."); }
    finally { setBusy(false); }
  }

  return <form onSubmit={submit} className="panel-stack">
    <section className="hero compact"><div><h1>Replace PDF Cover &amp; Footer Text</h1><p>Replace visible PDF text or the footer course name while preserving the cover artwork and page layout.</p></div></section>
    <section className="card"><div className="section-heading"><div><h3>Choose source PDF</h3><p>The uploaded original is never overwritten.</p></div></div>
      <FileField label="Source PDF" accept=".pdf" onChange={files => { setFile(files[0] || null); setJob(null); setError(""); }} help={file?.name || "PDF only"} />
    </section>
    <section className="card"><div className="section-heading"><div><h3>Text replacements</h3><p>Text is replaced throughout the PDF. When you also change the footer course name below, that centred footer text is handled separately.</p></div></div>
      {rows.map((row, index) => <div className="two-column" key={index}>
        <label className="input-label">Find text<input value={row.find} onChange={event => updateRow(index, "find", event.target.value)} placeholder="Existing cover text" /></label>
        <label className="input-label">Replace with<input value={row.replace} onChange={event => updateRow(index, "replace", event.target.value)} placeholder="New cover text" /></label>
      </div>)}
      <div className="editor-subpanel-actions"><button type="button" className="button secondary" onClick={() => setRows(current => [...current, { find: "", replace: "" }])} disabled={rows.length >= 50 || busy}>Add another replacement</button></div>
    </section>
    <section className="card"><div className="section-heading"><div><h3>Footer course name</h3><p>Changes only the centred course name in the footer. Copyright and page numbers stay unchanged.</p></div></div>
      <label className="input-label">Match footer name to cover replacement
        <select value={footerCoverRow ?? ""} onChange={event => { setFooterCoverRow(event.target.value === "" ? null : Number(event.target.value)); setFooterFind(""); setJob(null); setError(""); }}>
          <option value="">Use a separate footer name</option>
          {rows.map((row, index) => row.find.trim() && row.replace.trim()
            ? <option value={index} key={index}>{row.find} → {row.replace}</option>
            : null)}
        </select>
      </label>
      <div className="two-column">
        <label className="input-label">Existing footer course name<input value={effectiveFooterFind} onChange={event => { setFooterFind(event.target.value); setJob(null); setError(""); }} placeholder="Current course name" /></label>
        <label className="input-label">New footer course name<input value={effectiveFooterReplace} disabled={footerCoverRow !== null} onChange={event => { setFooterReplace(event.target.value); setJob(null); setError(""); }} placeholder="New course name" /></label>
      </div>
    </section>
    {error && <div className="error-box" role="alert">{error}</div>}
    <button className="button primary large" disabled={!file || (!rows.some(row => row.find.trim()) && !effectiveFooterFind.trim()) || busy} type="submit">{busy ? "Replacing text…" : "Replace PDF text"}</button>
    {job && <>
      {effectiveFooterFind.trim() && <p className="success-box">Footer course name replaced {job.details?.footer_matches ?? 0} time(s).</p>}
      <JobResult job={job} title="Updated PDF ready" downloadLabel="Download updated PDF" />
    </>}
  </form>;
}

/* -------------------------------------------------------
   MAIN APP
------------------------------------------------------- */

const tools: { id: Tab; label: string }[] = [
  { id: "formatter", label: "SLC Formatter" },
  { id: "gel-formatter", label: "GEL Formatter" },
  { id: "course-images", label: "Find & Add Images" },
  { id: "word-pdf", label: "Word → PDF" },
  { id: "pdf-editor", label: "PDF Editor" },
  { id: "pdf-replace", label: "Replace PDF Cover" },
  { id: "pdf-cover-text", label: "Replace Cover & Footer Text" },
];

function ThemeSwitch() {
  const [dark, setDark] = useState(false);

  useEffect(() => {
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    function syncTheme() {
      const selected = document.documentElement.dataset.theme;
      setDark(selected === "dark" || (selected === undefined && systemTheme.matches));
    }

    syncTheme();
    systemTheme.addEventListener("change", syncTheme);
    return () => systemTheme.removeEventListener("change", syncTheme);
  }, []);

  function toggleTheme() {
    const theme = dark ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    setDark(theme === "dark");
    try {
      localStorage.setItem("slc-theme", theme);
    } catch {
      // The switch still works for the current page when storage is unavailable.
    }
  }

  return (
    <button type="button" className="theme-switch" role="switch" aria-checked={dark} onClick={toggleTheme}>
      Dark mode
      <span className="theme-switch-track" aria-hidden="true" />
    </button>
  );
}

export default function Home() {
  const [tab, setTab] = useState<Tab>("formatter");

  return (
    <div className="app-shell">
      <aside className="tool-sidebar" aria-label="Workspace navigation">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">SLC</span>
          <div>
            <strong>Document Tools</strong>
            <small>South London College</small>
          </div>
        </div>

        <nav className="tabs" aria-label="Document tools">
          {tools.map(({ id, label }) => (
            <button
              key={id}
              type="button"
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setTab(id)}
            >
              <span className={`tool-icon tool-icon-${id}`} aria-hidden="true" />
              {label}
            </button>
          ))}
        </nav>
        <ThemeSwitch />
      </aside>

      <main className="workspace">
        {tab === "formatter" && <FormatterPanel />}
        {tab === "gel-formatter" && <GelFormatterPanel />}
        {tab === "course-images" && <CourseImagesPanel />}
        {tab === "word-pdf" && <WordPdfPanel />}
        {tab === "pdf-editor" && <PdfEditorPanel />}
        {tab === "pdf-replace" && <PdfCoverPanel />}
        {tab === "pdf-cover-text" && <PdfCoverTextPanel />}
      </main>
    </div>
  );
}
