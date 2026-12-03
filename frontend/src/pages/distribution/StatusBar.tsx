import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Card, CardContent } from '@/components/ui/card';
import type {
  TelegramStatus,
  TelegramSound,
  EmailStatusResponse,
  UploadQueueStats,
} from '@/types/api';

export interface StatusBarProps {
  // Bot config
  status: TelegramStatus | null;
  tokenInput: string;
  onTokenInputChange: (v: string) => void;
  onSaveToken: () => void;
  onClearToken: () => void;

  // Services
  emailStatus: EmailStatusResponse | null;

  // Quick stats
  pageCount: number;
  sounds: TelegramSound[];
  uploadStats: UploadQueueStats | null;
}

export function StatusBar({
  status,
  tokenInput,
  onTokenInputChange,
  onSaveToken,
  onClearToken,
  emailStatus,
  pageCount,
  sounds,
  uploadStats,
}: StatusBarProps) {
  const activeSounds = sounds.filter((s) => s.active).length;

  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
      {/* Card 1: Bot Status */}
      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold uppercase tracking-wider text-muted-foreground">Bot</p>
            {status?.bot_configured ? (
              status.bot_running ? (
                <Badge variant="success">Connected</Badge>
              ) : (
                <Badge variant="error">Error</Badge>
              )
            ) : (
              <Badge variant="secondary">Not Configured</Badge>
            )}
          </div>
          {status?.bot_username && (
            <p className="text-sm text-muted-foreground">
              <span className="font-mono font-bold text-foreground">@{status.bot_username}</span>
            </p>
          )}
          <div className="flex items-center gap-2">
            <Input
              type="password"
              value={tokenInput}
              onChange={(e) => onTokenInputChange(e.target.value)}
              placeholder="Bot token..."
              className="flex-1 h-8 text-xs"
            />
            <Button size="xs" onClick={onSaveToken} disabled={!tokenInput.trim()}>
              Save
            </Button>
            {status?.bot_configured && (
              <Button variant="destructive" size="xs" onClick={onClearToken}>
                Clear
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Card 2: Services */}
      <Card>
        <CardContent className="space-y-3 p-4">
          <p className="text-xs font-bold uppercase tracking-wider text-muted-foreground">Services</p>
          <div className="flex flex-wrap items-center gap-2">
            {status?.notion_configured ? (
              <Badge variant="success">Notion</Badge>
            ) : (
              <Badge variant="destructive">Notion Off</Badge>
            )}
            {emailStatus?.configured && (
              <Badge variant="info">{emailStatus.domain}</Badge>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Card 4: Quick Stats */}
      <Card>
        <CardContent className="space-y-3 p-4">
          <p className="text-xs font-bold uppercase tracking-wider text-muted-foreground">Quick Stats</p>
          <div className="grid grid-cols-3 gap-3 text-center">
            <div>
              <p className="text-2xl font-heading font-bold tabular-nums text-foreground">{pageCount}</p>
              <p className="text-[10px] text-muted-foreground">Pages</p>
            </div>
            <div>
              <p className="text-2xl font-heading font-bold tabular-nums text-foreground">{activeSounds}</p>
              <p className="text-[10px] text-muted-foreground">
                Sound{activeSounds !== 1 ? 's' : ''}{sounds.length > activeSounds ? ` / ${sounds.length}` : ''}
              </p>
            </div>
            <div>
              <p className="text-2xl font-heading font-bold tabular-nums text-foreground">
                {(uploadStats?.queued ?? 0) + (uploadStats?.uploading ?? 0)}
              </p>
              <p className="text-[10px] text-muted-foreground">Queue</p>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
