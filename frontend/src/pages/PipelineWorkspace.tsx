import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  ArrowLeftIcon,
  CloudArrowUpIcon,
  EnvelopeSimpleIcon,
  FolderIcon,
  HashIcon,
  WarningIcon,
  ArrowsClockwiseIcon,
} from '@phosphor-icons/react';
import { fetchApiResponse } from '../lib/api';
import { useWorkflowStore } from '../stores/workflowStore';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { PipelineWorkspace } from '../types/api';
import { PASSWORD_HIDDEN_LABEL, ROSTER_HIDDEN_LABEL, rosterEmailHidden } from '@/lib/rosterRedaction';

// A stalled R2 PUT must not leave the Upload button on "Uploading..." forever.
const UPLOAD_TIMEOUT_MS = 10 * 60 * 1000;

export function PipelineWorkspacePage() {
  const location = useLocation();
  const integrationId = useMemo(() => {
    const m = location.pathname.match(/^\/pipeline\/(.+)$/);
    return m ? decodeURIComponent(m[1]) : '';
  }, [location.pathname]);
  const navigate = useNavigate();
  const { addNotification } = useWorkflowStore();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const activeXhrsRef = useRef<Set<XMLHttpRequest>>(new Set());
  const mountedRef = useRef(true);

  const [workspace, setWorkspace] = useState<PipelineWorkspace | null>(null);
  const [loading, setLoading] = useState(false);
  // Each picked file uploads on its own, so the in-flight uploads are tracked
  // per upload rather than in one shared boolean: the first file to finish
  // must not re-enable the button or clear the progress line while the others
  // are still running.
  const uploadSeq = useRef(0);
  const [uploads, setUploads] = useState<Map<number, { name: string; pct: number }>>(
    () => new Map(),
  );
  const uploading = uploads.size > 0;
  const uploadProgress = useMemo(() => {
    const first = [...uploads.values()].find((u) => u.pct < 100) ?? [...uploads.values()][0];
    return first ? { name: first.name, pct: first.pct } : null;
  }, [uploads]);

  useEffect(() => {
    const activeXhrs = activeXhrsRef.current;
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      activeXhrs.forEach((xhr) => xhr.abort());
      activeXhrs.clear();
    };
  }, []);

  const fetchWorkspace = useCallback(async () => {
    if (!integrationId) return;
    setLoading(true);
    try {
      const resp = await fetchApiResponse(`/api/pipeline/${encodeURIComponent(integrationId)}/workspace`);
      if (!resp.ok) {
        const text = await resp.text();
        throw new Error(text || `Request failed (${resp.status})`);
      }
      const data = (await resp.json()) as PipelineWorkspace;
      setWorkspace(data);
    } catch (err) {
      addNotification('error', err instanceof Error ? err.message : 'Failed to load workspace');
    } finally {
      setLoading(false);
    }
  }, [integrationId, addNotification]);

  useEffect(() => {
    void fetchWorkspace();
  }, [fetchWorkspace]);

  const handleUpload = useCallback(async (file: File) => {
    if (!integrationId) return;
    const uploadId = ++uploadSeq.current;
    const reportUpload = (pct: number) =>
      setUploads((prev) => new Map(prev).set(uploadId, { name: file.name, pct }));
    reportUpload(0);
    try {
      // Step 1: get presigned PUT URL
      const presignResp = await fetchApiResponse(
        `/api/pipeline/${encodeURIComponent(integrationId)}/upload-presign`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            filename: file.name,
            content_type: file.type || 'video/mp4',
          }),
        },
      );
      if (!presignResp.ok) {
        const text = await presignResp.text();
        throw new Error(text || 'Failed to get upload URL');
      }
      const { url, filename: storedName } = (await presignResp.json()) as {
        url: string;
        key: string;
        filename?: string;
      };

      // Step 2: PUT directly to R2 with progress tracking
      await new Promise<void>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        activeXhrsRef.current.add(xhr);
        const finish = () => {
          activeXhrsRef.current.delete(xhr);
        };
        xhr.open('PUT', url);
        xhr.setRequestHeader('Content-Type', file.type || 'video/mp4');
        xhr.timeout = UPLOAD_TIMEOUT_MS;
        xhr.upload.addEventListener('progress', (e) => {
          if (mountedRef.current && e.lengthComputable) {
            reportUpload(Math.round((e.loaded / e.total) * 100));
          }
        });
        xhr.onload = () => {
          finish();
          if (xhr.status >= 200 && xhr.status < 300) resolve();
          else reject(new Error(`R2 PUT failed: ${xhr.status}`));
        };
        xhr.onerror = () => {
          finish();
          reject(new Error('R2 PUT network error'));
        };
        xhr.ontimeout = () => {
          finish();
          reject(new Error('R2 PUT timed out'));
        };
        xhr.onabort = () => {
          finish();
          reject(new Error('R2 PUT aborted'));
        };
        xhr.send(file);
      });

      if (!mountedRef.current) return;
      addNotification('success', `Uploaded ${storedName || file.name}`);
      await fetchWorkspace();
    } catch (err) {
      if (mountedRef.current) {
        addNotification('error', err instanceof Error ? err.message : 'Upload failed');
      }
    } finally {
      setUploads((prev) => {
        const next = new Map(prev);
        next.delete(uploadId);
        return next;
      });
    }
  }, [integrationId, addNotification, fetchWorkspace]);

  const onFilePicked = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    files.forEach((f) => void handleUpload(f));
    e.target.value = ''; // reset so same file can be picked again
  };

  if (loading && !workspace) {
    return (
      <div className="p-6 text-sm text-muted-foreground">Loading workspace...</div>
    );
  }

  if (!workspace) {
    return (
      <div className="p-6 space-y-3">
        <Button variant="ghost" size="sm" onClick={() => navigate('/pipeline')}>
          <ArrowLeftIcon size={14} weight="bold" className="mr-1" />
          Back to Pipeline
        </Button>
        <div className="text-sm text-destructive">Failed to load workspace.</div>
      </div>
    );
  }

  const { page, r2: r2State, cookie_status } = workspace;
  // A page with no upload target (0) has made no measurable progress; do not
  // divide by zero (NaN%, or Infinity clamped to 100%).
  const progressPct =
    r2State.target > 0 ? Math.min(100, Math.round((r2State.object_count / r2State.target) * 100)) : 0;

  return (
    <div className="p-4 space-y-4">
      {/* ── Header ─────────────────────────────────────────── */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={() => navigate('/pipeline')}>
            <ArrowLeftIcon size={14} weight="bold" className="mr-1" />
            Pipeline
          </Button>
          <h1 className="text-2xl font-heading font-bold">{page.name}</h1>
          {page.pipeline && (
            <Badge variant="secondary" className="text-[10px]">{page.pipeline}</Badge>
          )}
          {page.page_type && (
            <Badge variant="info" className="text-[10px]">{page.page_type}</Badge>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => void fetchWorkspace()} disabled={loading}>
            <ArrowsClockwiseIcon size={14} weight="bold" className={`mr-1 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </div>
      </div>

      {/* ── Status bar (3 cards) ───────────────────────────── */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {/* Email card */}
        <div className="rounded-md border border-border bg-card p-3 space-y-1">
          <div className="text-xs font-bold uppercase tracking-wide text-muted-foreground flex items-center gap-1">
            <EnvelopeSimpleIcon size={11} weight="bold" />
            Email
          </div>
          {page.email_alias ? (
            <div className="text-xs font-mono truncate" title={page.email_alias}>
              {page.email_alias}
            </div>
          ) : rosterEmailHidden(page) ? (
            <div className="text-xs"><span className="italic text-muted-foreground/60" title="Credential fields are no longer served to the unauthenticated UI">{ROSTER_HIDDEN_LABEL}</span></div>
          ) : (
            <div className="text-xs text-muted-foreground">— not minted —</div>
          )}
          <div className="text-[10px] text-muted-foreground">pw: <span className="italic">{PASSWORD_HIDDEN_LABEL}</span></div>
        </div>

        {/* R2 / Cookie card */}
        <div className="rounded-md border border-border bg-card p-3 space-y-1">
          <div className="text-xs font-bold uppercase tracking-wide text-muted-foreground flex items-center gap-1">
            <FolderIcon size={11} weight="bold" />
            Storage / Cookies
          </div>
          {r2State.prefix ? (
            <div className="text-xs font-mono truncate" title={`${r2State.bucket}/${r2State.prefix}`}>
              {r2State.prefix}
            </div>
          ) : (
            <div className="text-xs text-muted-foreground">— no R2 prefix —</div>
          )}
          <div className="text-[10px] text-muted-foreground">
            Cookies: <Badge variant={cookie_status === 'valid' ? 'success' : 'warning'} className="text-[9px] ml-1">{cookie_status}</Badge>
          </div>
        </div>
      </div>

      {/* ── Progress + Upload zone ─────────────────────────── */}
      <div className="rounded-md border border-border bg-card p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <div className="text-sm font-bold">
              Content progress: {r2State.object_count} / {r2State.target}
            </div>
          </div>
          <Button
            size="sm"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading || !r2State.configured || !r2State.prefix}
          >
            <CloudArrowUpIcon size={14} weight="bold" className="mr-1" />
            {uploading ? 'Uploading...' : 'Upload Video'}
          </Button>
          <input
            ref={fileInputRef}
            type="file"
            accept="video/*"
            multiple
            className="hidden"
            onChange={onFilePicked}
          />
        </div>

        {/* Progress bar */}
        <div className="h-2 bg-muted rounded overflow-hidden">
          <div
            className="h-full bg-[var(--brand-gradient)] transition-all"
            style={{ width: `${progressPct}%` }}
          />
        </div>

        {/* Per-upload progress */}
        {uploadProgress && (
          <div className="text-xs text-muted-foreground">
            <span className="font-mono">{uploadProgress.name}</span> — {uploadProgress.pct}%
          </div>
        )}

        {/* Configuration warnings */}
        {!r2State.configured && (
          <div className="text-xs text-destructive flex items-center gap-1">
            <WarningIcon size={12} weight="bold" />
            R2 not configured
          </div>
        )}
        {r2State.configured && !r2State.prefix && (
          <div className="text-xs text-warning flex items-center gap-1">
            <WarningIcon size={12} weight="bold" />
            No R2 prefix on this page — re-run setup
          </div>
        )}
      </div>

      {/* ── R2 file list ───────────────────────────────────── */}
      <div className="rounded-md border border-border bg-card overflow-hidden">
        <div className="px-3 py-2 border-b border-border">
          <div className="text-xs font-bold uppercase tracking-wide text-muted-foreground">
            Videos in R2 ({r2State.object_count})
          </div>
        </div>
        {r2State.object_count === 0 ? (
          <div className="px-3 py-8 text-center text-xs text-muted-foreground">
            No videos uploaded yet. Click "Upload Video" above to add the first one.
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th className="text-left px-3 py-2 font-bold">Filename</th>
                <th className="text-left px-3 py-2 font-bold w-20">Size</th>
                <th className="text-left px-3 py-2 font-bold w-32">Uploaded</th>
              </tr>
            </thead>
            <tbody>
              {r2State.objects.map((obj) => {
                return (
                  <tr key={obj.key} className="border-t border-border hover:bg-muted/20">
                    <td className="px-3 py-2 font-mono text-xs truncate max-w-[400px]" title={obj.filename}>
                      {obj.filename}
                    </td>
                    <td className="px-3 py-2 text-xs text-muted-foreground">
                      {(obj.size / 1024 / 1024).toFixed(1)} MB
                    </td>
                    <td className="px-3 py-2 text-xs text-muted-foreground">
                      {obj.last_modified ? new Date(obj.last_modified).toLocaleDateString() : '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {/* Footer info */}
      <div className="text-xs text-muted-foreground flex items-center gap-3 pt-2">
        {page.notion_page_id && (
          <a
            href={`https://www.notion.so/${page.notion_page_id.replace(/-/g, '')}`}
            target="_blank"
            rel="noreferrer"
            className="hover:text-foreground transition-colors flex items-center gap-1"
          >
            <HashIcon size={11} weight="bold" />
            Open in Notion
          </a>
        )}
      </div>
    </div>
  );
}
