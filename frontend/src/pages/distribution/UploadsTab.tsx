import { useMemo } from 'react';
import { XIcon } from '@phosphor-icons/react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { UploadJob, RosterPage } from '@/types/api';

export interface UploadsTabProps {
  uploadJobs: UploadJob[];
  onCancelUploadJob: (jobId: string) => void;

  // Upload form (inline, not modal)
  showUploadForm: boolean;
  uploadTarget: RosterPage | null;
  uploadDesc: string;
  onUploadDescChange: (v: string) => void;
  uploadHashtags: string;
  onUploadHashtagsChange: (v: string) => void;
  uploadSound: string;
  onUploadSoundChange: (v: string) => void;
  uploadSchedule: string;
  onUploadScheduleChange: (v: string) => void;
  uploadScheduleDay: string;
  onUploadScheduleDayChange: (v: string) => void;
  uploadStealth: boolean;
  onUploadStealthChange: (v: boolean) => void;
  submittingUpload: boolean;
  onSubmitUpload: (videoPath: string) => void;
  onCloseUploadForm: () => void;
}

export function UploadsTab({
  uploadJobs,
  onCancelUploadJob,
  showUploadForm,
  uploadTarget,
  uploadDesc,
  onUploadDescChange,
  uploadHashtags,
  onUploadHashtagsChange,
  uploadSound,
  onUploadSoundChange,
  uploadSchedule,
  onUploadScheduleChange,
  uploadScheduleDay,
  onUploadScheduleDayChange,
  uploadStealth,
  onUploadStealthChange,
  submittingUpload,
  onSubmitUpload,
  onCloseUploadForm,
}: UploadsTabProps) {
  const activeJobs = useMemo(
    () => uploadJobs.filter((j) => j.status === 'queued' || j.status === 'uploading'),
    [uploadJobs],
  );

  const heldJobs = useMemo(
    () => uploadJobs.filter((j) => j.status === 'held'),
    [uploadJobs],
  );

  const recentJobs = useMemo(
    () =>
      uploadJobs
        .filter((j) => j.status === 'completed' || j.status === 'failed' || j.status === 'cancelled')
        // The queue file is oldest-first, so order by creation time (newest first) before taking the 10 most recent.
        .slice()
        .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
        .slice(0, 10),
    [uploadJobs],
  );

  return (
    <div className="space-y-4">
      {/* Upload Form (inline when target selected) */}
      {showUploadForm && uploadTarget && (
        <div className="rounded-[var(--border-radius)] border border-border bg-card shadow-[var(--shadow)] p-6 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-heading font-bold">
              Upload to {uploadTarget.name}
            </h2>
            <button
              type="button"
              className="text-muted-foreground hover:text-foreground"
              onClick={onCloseUploadForm}
            >
              <XIcon size={18} weight="bold" />
            </button>
          </div>

          <div className="space-y-3">
            <div>
              <label className="text-xs font-bold text-muted-foreground block mb-1">Video Path</label>
              <Input
                type="text"
                id="upload-video-path"
                placeholder="projects/myproject/burned/batch_001/video.mp4"
                className="text-sm"
              />
            </div>

            <div>
              <label className="text-xs font-bold text-muted-foreground block mb-1">Description</label>
              <textarea
                className="w-full rounded-[var(--border-radius)] border border-border bg-transparent px-3 py-2 text-sm resize-none h-20"
                placeholder="Caption text..."
                value={uploadDesc}
                onChange={(e) => onUploadDescChange(e.target.value)}
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-xs font-bold text-muted-foreground block mb-1">Hashtags (comma-separated)</label>
                <Input
                  type="text"
                  placeholder="#fyp, #viral"
                  className="text-sm"
                  value={uploadHashtags}
                  onChange={(e) => onUploadHashtagsChange(e.target.value)}
                />
              </div>
              <div>
                <label className="text-xs font-bold text-muted-foreground block mb-1">Sound Name (optional)</label>
                <Input
                  type="text"
                  placeholder="trending_sound"
                  className="text-sm"
                  value={uploadSound}
                  onChange={(e) => onUploadSoundChange(e.target.value)}
                />
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <label className="text-xs font-bold text-muted-foreground block mb-1">Schedule (HH:MM, optional)</label>
                <Input
                  type="text"
                  placeholder="15:00"
                  className="text-sm"
                  value={uploadSchedule}
                  onChange={(e) => onUploadScheduleChange(e.target.value)}
                />
              </div>
              <div>
                <label className="text-xs font-bold text-muted-foreground block mb-1">Day of Month</label>
                <Input
                  type="number"
                  min="1"
                  max="31"
                  placeholder="12"
                  className="text-sm"
                  value={uploadScheduleDay}
                  onChange={(e) => onUploadScheduleDayChange(e.target.value)}
                />
              </div>
              <div className="flex items-end pb-1">
                <label className="flex items-center gap-2 text-sm cursor-pointer">
                  <input
                    type="checkbox"
                    checked={uploadStealth}
                    onChange={(e) => onUploadStealthChange(e.target.checked)}
                    className="rounded border border-border"
                  />
                  <span className="text-xs font-bold">Stealth Mode</span>
                </label>
              </div>
            </div>
          </div>

          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onCloseUploadForm}>
              Cancel
            </Button>
            <Button
              size="sm"
              disabled={submittingUpload}
              onClick={() => {
                const videoInput = document.getElementById('upload-video-path') as HTMLInputElement;
                if (videoInput?.value) {
                  onSubmitUpload(videoInput.value);
                }
              }}
            >
              {submittingUpload ? 'Submitting...' : 'Queue Upload'}
            </Button>
          </div>
        </div>
      )}

      {/* Upload Queue */}
      {(activeJobs.length > 0 || recentJobs.length > 0) && (
        <div className="rounded-[var(--border-radius)] border border-border bg-card shadow-[var(--shadow)] p-4 space-y-3">
          <h2 className="text-sm font-heading font-bold">Upload Queue</h2>

          {activeJobs.length > 0 && (
            <div className="space-y-2">
              {activeJobs.map((job) => (
                <div
                  key={job.job_id}
                  className="flex items-center justify-between rounded-[var(--border-radius)] border border-border px-3 py-2"
                >
                  <div className="flex items-center gap-2">
                    <Badge
                      variant={job.status === 'uploading' ? 'active' : 'secondary'}
                      className="text-[10px]"
                    >
                      {job.status}
                    </Badge>
                    <span className="text-xs font-bold">{job.account_name}</span>
                    <span className="text-[10px] text-muted-foreground truncate max-w-[200px]">
                      {job.video_path.split('/').pop()}
                    </span>
                  </div>
                  {job.status === 'queued' && (
                    <Button
                      size="xs"
                      variant="outline"
                      className="text-[10px] h-5"
                      onClick={() => onCancelUploadJob(job.job_id)}
                    >
                      Cancel
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}

          {recentJobs.length > 0 && (
            <div className="space-y-1">
              <h3 className="text-[10px] font-bold text-muted-foreground uppercase">Recent</h3>
              {recentJobs.map((job) => (
                <div
                  key={job.job_id}
                  className="flex items-center gap-2 text-[11px] text-muted-foreground"
                >
                  <Badge
                    variant={
                      job.status === 'completed' ? 'success' : job.status === 'failed' ? 'error' : 'secondary'
                    }
                    className="text-[9px]"
                  >
                    {job.status}
                  </Badge>
                  <span className="font-bold">{job.account_name}</span>
                  <span className="truncate max-w-[200px]">{job.video_path.split('/').pop()}</span>
                  {job.error && (
                    <span className="text-destructive truncate max-w-[200px]" title={job.error}>{job.error}</span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {heldJobs.length > 0 && (
        <section
          aria-labelledby="held-uploads-heading"
          className="rounded-[var(--border-radius)] border border-border bg-card shadow-[var(--shadow)] p-4 space-y-3"
        >
          <h2 id="held-uploads-heading" className="text-sm font-heading font-bold">Held uploads</h2>
          {heldJobs.map((job) => (
            <div key={job.job_id} className="rounded-[var(--border-radius)] border border-border px-3 py-2 space-y-2">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant="warning">held</Badge>
                <span className="font-bold">{typeof job.account_name === 'string' ? job.account_name : 'Unknown account'}</span>
                <span className="break-all text-muted-foreground">
                  {typeof job.video_path === 'string' ? job.video_path.split('/').pop() : 'Unknown video'}
                </span>
              </div>
              <p className="text-xs break-words">
                {typeof job.error === 'string' && job.error ? job.error : 'This upload requires reconciliation before execution or resubmission.'}
              </p>
              <p className="text-[10px] text-muted-foreground break-all">Job {job.job_id}</p>
            </div>
          ))}
        </section>
      )}

      {/* Empty state when no form and no jobs */}
      {!showUploadForm && activeJobs.length === 0 && recentJobs.length === 0 && heldJobs.length === 0 && (
        <div className="rounded-[var(--border-radius)] border border-border bg-muted px-4 py-8 text-center text-muted-foreground">
          No uploads in progress. Click "Upload" on a page in the Roster tab to queue a video.
        </div>
      )}
    </div>
  );
}
