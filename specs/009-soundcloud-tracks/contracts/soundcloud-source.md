# Contract: SoundCloud source

This contract extends the 001 source-adapter contract and the 004 short-link contract. Every
rule not named here is unchanged.

## Recognition (`recognize_source_url`, `supported_host`)

- **Supported hosts.** Add `soundcloud.com`, `www.soundcloud.com`, `m.soundcloud.com` and
  `on.soundcloud.com`. Scheme-less and `http://` forms are upgraded to https, as for the other
  hosts.
- **Routes.**
  - A track or secret track becomes `SourceRoute("soundcloud", media_id, canonical, "audio")`.
  - `on.soundcloud.com/<code>` becomes `SourceRoute("soundcloud", code, …, "short_link")`.
  - Collections and reserved paths are classified as in [data-model.md](../data-model.md).
- **No source contact.** Recognition never contacts SoundCloud. The query is ignored, including
  `?in=<artist>/sets/<set>`: a track viewed inside a set is still one track.

## Short-link resolution

Same rules as 004 (contracts/linkedin-short-links):
- one anonymous `HEAD`, redirects never followed;
- no cookies read;
- the rate class `metadata` for platform `soundcloud`;
- within the inspect deadline.

Destination checks, in order:
1. A `404` or `410` is `not_found`.
2. Not a redirect, or no `Location`, is `no_redirect`.
3. An unparsable location is `outside_soundcloud`.
4. A host of `on.soundcloud.com` is `too_many_redirects`.
5. Not https, a host outside {`soundcloud.com`, `www.soundcloud.com`, `m.soundcloud.com`},
   credentials, or a port other than 443/default is `outside_soundcloud`.
6. The path is recognized without the query:
   - a track is resolved;
   - a collection raises `unsupported_collection`;
   - anything else is `not_a_track`.

The diagnostic event records `resolution` and `resolved_url` (query-free) through
`openmedia.diagnostic` only, as for LinkedIn. Identity binding adopts the resolved track route.

## Normalization (`normalize_info`)

1. `allowed_extractors` gains exactly `Soundcloud`, which loads only the track extractor;
   `extractor_key` `Soundcloud` maps to platform `soundcloud`.
2. A SoundCloud route keeps its own `media_id` and `canonical_url`. A mismatched platform is
   still `invalid_source_response`.
3. Audio-only formats with a known audio codec are candidates when either:
   - the protocol is `https`, or `http` with an `https://` URL (progressive); or
   - the protocol is `m3u8_native` with an `https://` URL (HLS).

   The extension must be `m4a`, `mp4`, `opus`, `webm` or `mp3` for a progressive file, and `m4a`,
   `mp4` or `mp3` for HLS: only fMP4 and MP3 playlists are joined.
4. The original-file format (`format_id == "download"`) is always removed (FR-013), even if
   it is ever offered anonymously. Encrypted streams (`format_id` starting `hls-aes`) are removed.
   Previews (R2) are removed. If audio candidates existed and all were previews,
   `preview_only` is raised. No candidates at all gives the existing `no_native_audio`.
5. An HLS format is dropped when a progressive candidate has the same `acodec` and bitrate.
6. An HLS size estimate is multiplied by 1.03, rounded up, and stays `estimated`.
7. YouTube, LinkedIn and Instagram normalization is unchanged: their protocol set stays
   `{"https"}` and their extension set stays `{mp4, webm, m4a, opus}`.

## Choice

`media_kind = AUDIO`, so the existing YouTube Music ranking applies (`choices._pick_audio`):
- eligible AAC in M4A/MP4 first, the highest bitrate whose size fits;
- then all native audio.

The single choice is automatic.

## Segmented download (`YtDlpAdapter.download`, `transport_ref.protocol == "hls"`)

1. `rate_control.acquire(platform, "media")` once for the download, and the transport's existing
   per-request hook on every HTTP request (the playlist and each piece).
2. `transport.fetch_metadata(playlist_url)`:
   - `403` or `410` raises `unavailable` with detail `expired_url`, so refresh runs once;
   - `429` raises `rate_limited`;
   - any other non-2xx raises `unavailable`.
3. Parse the playlist (data-model `HlsMediaPlaylist`); any violation is `format_unavailable`.
4. `transport.download_pieces([init?] + segments, selected.<ext>, output_limit, workspace_limit,
   headers, deadline)`. The pieces are written in order into one owned file. The output limit
   and workspace limit apply to the running total. Each piece maps its status exactly as a
   single download does: a `403`/`410` piece is `expired_url` and the refresh restarts from
   piece one. Any failure deletes the partial file.
5. Validate:
   - signature: `m4a` must have `ftyp` at offset 4; `mp3` must start with `ID3` or an MPEG frame
     sync;
   - ffprobe: exactly one audio stream of the expected codec family and no video stream,
     ignoring attached pictures.

   Measured duration is returned.

The result's `actual_bytes` equals the sum of the piece bodies, and the file equals their
concatenation.

## Unchanged guarantees

- No cookies, logins or `cookiefile`.
- No FFmpeg on this path.
- Every request goes through the guarded transport's address pinning and redirect policy.
- The fixed deadlines, the 50,000,000-byte cap and workspace cleanup still apply.
- Links appear only in `openmedia.diagnostic`.
