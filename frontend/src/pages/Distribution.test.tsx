import { describe, expect, it } from 'vitest';
import type { RosterPage } from '@/types/api';
import { buildUploadSubmitRequest } from './Distribution';

// The Uploads form hands these strings straight to POST /api/upload/submit.
// The backend `SubmitRequest` (routers/upload.py) and the stored record-shape
// check (services/upload.py) both depend on this normalisation: Pydantic's
// `schedule_day: int | None` rejects a non-numeric string, and the stored row
// requires `type(schedule_day) is int` or null; an empty sound or schedule
// must be null rather than ''.

const uploadTarget = { name: 'linked' } as RosterPage;

type Args = Parameters<typeof buildUploadSubmitRequest>[0];

function build(overrides: Partial<Args> = {}) {
  return buildUploadSubmitRequest({
    videoPath: '/tmp/clip.mp4',
    uploadTarget,
    uploadDesc: 'a caption',
    uploadHashtags: '',
    uploadSound: '',
    uploadSchedule: '',
    uploadScheduleDay: '',
    uploadStealth: true,
    ...overrides,
  });
}

describe('buildUploadSubmitRequest', () => {
  it('splits hashtags on commas, trims each one and drops blank entries', () => {
    expect(build({ uploadHashtags: '#a, ,#b' }).hashtags).toEqual(['#a', '#b']);
    expect(build({ uploadHashtags: ' #a ,, #b ,,' }).hashtags).toEqual(['#a', '#b']);
    expect(build({ uploadHashtags: '   ' }).hashtags).toEqual([]);
  });

  it('turns a blank sound and schedule into null, never an empty string', () => {
    const request = build({ uploadSound: '', uploadSchedule: '' });

    expect(request.sound_name).toBeNull();
    expect(request.schedule_time).toBeNull();

    const blank = build({ uploadSound: '   ', uploadSchedule: '   ' });

    expect(blank.sound_name).toBeNull();
    expect(blank.schedule_time).toBeNull();
  });

  it('trims a present sound name and schedule time', () => {
    const request = build({ uploadSound: '  original sound  ', uploadSchedule: ' 18:30 ' });

    expect(request.sound_name).toBe('original sound');
    expect(request.schedule_time).toBe('18:30');
  });

  it('sends schedule_day as a number or null, never the raw string', () => {
    expect(build({ uploadScheduleDay: '12' }).schedule_day).toBe(12);
    expect(build({ uploadScheduleDay: ' 12 ' }).schedule_day).toBe(12);
    expect(build({ uploadScheduleDay: '' }).schedule_day).toBeNull();
    expect(build({ uploadScheduleDay: '   ' }).schedule_day).toBeNull();

    const stored = build({ uploadScheduleDay: '12' }).schedule_day;
    expect(typeof stored === 'number').toBe(true);
  });

  it('carries the remaining fields through unchanged', () => {
    expect(build({ uploadStealth: false })).toEqual({
      video_path: '/tmp/clip.mp4',
      account_name: 'linked',
      description: 'a caption',
      hashtags: [],
      sound_name: null,
      schedule_time: null,
      schedule_day: null,
      stealth: false,
      headless: true,
    });
  });
});
