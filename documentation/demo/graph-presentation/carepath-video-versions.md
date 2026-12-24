# CarePath graph-generation video

The four-minute CarePath document-to-knowledge-graph teaching video. It uses Indian-English synthesized narration, a growing circular-node graph, a left-hand step list and compact captions.

| Edition | Video | Narrative | Storyboard | Captions |
| --- | --- | --- | --- | --- |
| v7: icons and plain-language labels | [MP4](video-2026-10-14-v7/carepath-growing-knowledge-graph.mp4) | [Transcript](video-2026-10-14-v7/transcript.md) | [JSON](video-2026-10-14-v7/storyboard.json) | [SRT](video-2026-10-14-v7/captions.srt) |

The folder also includes a poster and verification record. The video is 1920 x 1080 at 24 fps, H.264 with AAC audio, burned-in captions and a selectable subtitle track. Download the MP4 if GitHub does not offer playback.

## Example and scope

The example uses local CarePath user stories, architecture and traceability documents under `documentation/demo/docs`. The files were converted with MarkItDown and the selected prepared AI proposals were checked using the project graph builder, evidence validator and entity merger.

The displayed graph is a focused subset of the complete graph. AI proposals, vector values, search and grouping visuals are teaching illustrations; the video is not a live application recording. In v7, friendly display labels replace requirement IDs and code symbols while the original source evidence remains authoritative.

v7 is the newest finished film. v8 and v9 are the scripts of the next one, which has not been
rendered here. Editions v1 to v6 were removed on 22 December 2026 and are in git history at
`fa9f9cf`; `video-2026-10-14-v7/build_video.py` reads files of v2, v4 and v5, so check those
out from there before rendering v7 again.
