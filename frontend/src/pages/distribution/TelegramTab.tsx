import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { TelegramPoster, RosterPage } from '@/types/api';

export interface TelegramTabProps {
  posters: TelegramPoster[];
  rosterPages: RosterPage[];

  // Posters
  newPosterName: string;
  onNewPosterNameChange: (v: string) => void;
  newPosterChatId: string;
  onNewPosterChatIdChange: (v: string) => void;
  onAddPoster: () => void;
  onRemovePoster: (posterId: string) => void;
  onUnassignPage: (posterId: string, pageId: string, pageName: string) => void;
  posterSelectedPages: Record<string, Set<string>>;
  posterAssignOpen: Record<string, boolean>;
  assignLoading: string | null;
  onTogglePageSelection: (posterId: string, pageId: string) => void;
  onSelectAllPages: (posterId: string, pageIds: string[]) => void;
  onClearPageSelection: (posterId: string) => void;
  onAssignPages: (posterId: string) => void;
  onOpenAssign: (posterId: string) => void;
  onCloseAssign: (posterId: string) => void;


}

export function TelegramTab({
  posters,
  rosterPages,
  newPosterName,
  onNewPosterNameChange,
  newPosterChatId,
  onNewPosterChatIdChange,
  onAddPoster,
  onRemovePoster,
  onUnassignPage,
  posterSelectedPages,
  posterAssignOpen,
  assignLoading,
  onTogglePageSelection,
  onSelectAllPages,
  onClearPageSelection,
  onAssignPages,
  onOpenAssign,
  onCloseAssign,
}: TelegramTabProps) {
  return (
    <div className="space-y-6">
      {/* Posters */}
      <Card>
        <CardHeader>
          <CardTitle>Posters</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {posters.length > 0 && (
            <div className="space-y-4">
              {posters.map((poster) => {
                const assignedPages = rosterPages.filter((p) => poster.page_ids.includes(p.integration_id));
                const unassignedPages = rosterPages.filter(
                  (p) => !posters.some((pr) => pr.page_ids.includes(p.integration_id)),
                );
                const isAssignOpen = posterAssignOpen[poster.poster_id] ?? false;
                const selected = posterSelectedPages[poster.poster_id] ?? new Set<string>();

                return (
                  <div
                    key={poster.poster_id}
                    className="rounded-[var(--border-radius)] border border-border bg-card shadow-[0_8px_24px_rgba(0,0,0,0.55)]"
                  >
                    {/* Poster header */}
                    <div className="flex items-start justify-between border-b border-border p-4">
                      <div>
                        <p className="text-lg font-heading text-foreground">{poster.name}</p>
                        <p className="text-xs text-muted-foreground">
                          {assignedPages.length} page{assignedPages.length !== 1 ? 's' : ''} assigned
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <Button variant="destructive" size="xs" onClick={() => onRemovePoster(poster.poster_id)}>
                          Remove
                        </Button>
                      </div>
                    </div>

                    {/* Assigned pages */}
                    {assignedPages.length > 0 && (
                      <div className="border-b border-border p-4">
                        <p className="mb-2 text-xs font-bold uppercase tracking-wider text-muted-foreground">
                          Assigned Pages
                        </p>
                        <div className="grid grid-cols-3 gap-2 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
                          {assignedPages.map((p) => (
                            <div
                              key={p.integration_id}
                              className="group relative flex flex-col items-center gap-1.5 rounded-[var(--border-radius)] border border-primary/30 bg-primary/5 p-2 text-center"
                            >
                              <button
                                type="button"
                                onClick={() => onUnassignPage(poster.poster_id, p.integration_id, p.name)}
                                className="absolute -right-1.5 -top-1.5 flex h-4 w-4 items-center justify-center rounded-full border border-border bg-destructive text-[10px] font-bold text-white opacity-0 transition-opacity group-hover:opacity-100"
                                title={`Remove ${p.name}`}
                              >
                                ×
                              </button>
                              {p.picture ? (
                                <img src={p.picture} alt={p.name} className="h-8 w-8 rounded-full border border-border object-cover" />
                              ) : (
                                <div className="flex h-8 w-8 items-center justify-center rounded-full border border-border bg-muted text-xs font-bold text-muted-foreground">
                                  {p.name.charAt(0).toUpperCase()}
                                </div>
                              )}
                              <span className="text-[11px] font-medium leading-tight text-foreground">{p.name}</span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Assign pages panel */}
                    <div className="p-4">
                      {!isAssignOpen ? (
                        <Button
                          variant="outline"
                          onClick={() => {
                            onClearPageSelection(poster.poster_id);
                            onOpenAssign(poster.poster_id);
                          }}
                          disabled={unassignedPages.length === 0}
                        >
                          {unassignedPages.length > 0
                            ? `+ Assign Pages (${unassignedPages.length} available)`
                            : 'All pages assigned'}
                        </Button>
                      ) : (
                        <div className="space-y-3">
                          <div className="flex items-center justify-between">
                            <p className="text-xs font-bold uppercase tracking-wider text-muted-foreground">
                              Select pages to assign
                            </p>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => onSelectAllPages(poster.poster_id, unassignedPages.map((p) => p.integration_id))}
                                className="text-xs font-medium text-primary hover:underline"
                              >
                                Select All
                              </button>
                              <span className="text-xs text-muted-foreground">|</span>
                              <button
                                type="button"
                                onClick={() => onClearPageSelection(poster.poster_id)}
                                className="text-xs font-medium text-muted-foreground hover:underline"
                              >
                                Clear
                              </button>
                            </div>
                          </div>

                          <div className="grid grid-cols-3 gap-2 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
                            {unassignedPages.map((p) => {
                              const isSelected = selected.has(p.integration_id);
                              return (
                                <button
                                  key={p.integration_id}
                                  type="button"
                                  onClick={() => onTogglePageSelection(poster.poster_id, p.integration_id)}
                                  className={`relative flex flex-col items-center gap-1.5 rounded-[var(--border-radius)] border p-2 text-center transition-all ${
                                    isSelected
                                      ? 'border-primary bg-primary/10 ring-2 ring-primary/40'
                                      : 'border-border bg-card hover:border-muted-foreground hover:bg-muted/50'
                                  }`}
                                >
                                  <div
                                    className={`absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-sm border transition-all ${
                                      isSelected ? 'border-primary bg-primary text-white' : 'border-border bg-card'
                                    }`}
                                  >
                                    {isSelected && (
                                      <svg className="h-3 w-3" viewBox="0 0 12 12" fill="none">
                                        <path d="M2.5 6L5 8.5L9.5 3.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                                      </svg>
                                    )}
                                  </div>
                                  {p.picture ? (
                                    <img src={p.picture} alt={p.name} className="h-8 w-8 rounded-full border border-border object-cover" />
                                  ) : (
                                    <div className="flex h-8 w-8 items-center justify-center rounded-full border border-border bg-muted text-xs font-bold text-muted-foreground">
                                      {p.name.charAt(0).toUpperCase()}
                                    </div>
                                  )}
                                  <span className="text-[11px] font-medium leading-tight text-foreground">{p.name}</span>
                                </button>
                              );
                            })}
                          </div>

                          <div className="flex items-center gap-2">
                            <Button
                              onClick={() => onAssignPages(poster.poster_id)}
                              disabled={selected.size === 0 || assignLoading === poster.poster_id}
                            >
                              {assignLoading === poster.poster_id
                                ? 'Assigning...'
                                : `Assign ${selected.size > 0 ? `${selected.size} Page${selected.size > 1 ? 's' : ''}` : 'Pages'}`}
                            </Button>
                            <Button
                              variant="outline"
                              onClick={() => {
                                onClearPageSelection(poster.poster_id);
                                onCloseAssign(poster.poster_id);
                              }}
                            >
                              Cancel
                            </Button>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {posters.length === 0 && (
            <p className="text-sm text-muted-foreground">No posters configured yet.</p>
          )}

          <div className="border-t border-border pt-4">
            <p className="mb-2 text-xs font-bold uppercase tracking-wider text-muted-foreground">Add Poster</p>
            <div className="flex items-center gap-2">
              <Input
                value={newPosterName}
                onChange={(e) => onNewPosterNameChange(e.target.value)}
                placeholder="Name"
                className="flex-1"
              />
              <Input
                type="number"
                value={newPosterChatId}
                onChange={(e) => onNewPosterChatIdChange(e.target.value)}
                placeholder="Group ID"
                className="w-40"
              />
              <Button
                onClick={onAddPoster}
                disabled={!newPosterName.trim() || !newPosterChatId.trim()}
              >
                Add Poster
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

    </div>
  );
}
