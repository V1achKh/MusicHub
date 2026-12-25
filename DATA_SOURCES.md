# Data source scope

| Origin | Implemented use | Legal/operational restrictions |
|---|---|---|
| Own local files | Navidrome reads them; Hub upload to managed storage | User must have rights; no public distribution, no external protected music acquisition. |
| MusicBrainz core | Optional metadata search | [Core CC0/license distinction](https://musicbrainz.org/doc/About/Data_License), [API conditions](https://musicbrainz.org/doc/MusicBrainz_API); no supplementary tags/ratings/cover art presumed CC0, explicit contact and rate limit. |
| Spotify/Yandex | User-supplied exports to metadata importer | No acquiring audio; official data export/terms: [Spotify](https://support.spotify.com/us/article/understanding-your-data/), [Spotify developer policy](https://developer.spotify.com/personal/documentation/policy), [Yandex ID data archives](https://yandex.ru/support/id/ru/personal-data). No hidden Yandex API, cookies, or training on protected provider content. |
| ListenBrainz | Optional offline dataset model, synthetic examples included | [Terms](https://listenbrainz.org/terms-of-service/) and [datadumps](https://listenbrainz.readthedocs.io/en/latest/users/listenbrainz-dumps.html). Only permitted data; validate licenses, provenance. No real user history included or sent by default. |
| Last.fm, Deezer, RYM, YouTube, SoundCloud and other streaming services | No runtime catalog/stream adapters in release; external official links only as appropriate | See full architecture §8.5–8.8. No unauthorized audio downloader. SDK/search if considered later requires current official terms and permission. |
| Explicit direct-file acquisition | Disabled; operator-approved direct asset manifest only | Separate explicit source/rights permission required; no arbitrary links, hidden tokens, stream extraction or P2P. Manifest example intentionally disabled. |

See architecture V7 §13 for legal considerations. This does not constitute a legal guarantee.
