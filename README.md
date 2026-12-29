# Website Check After Deploy

A GitHub Action that opens your website after a deploy and fails the job when visitors or search engines would find it broken. It needs no account and no key.

The deploy can be green while the site is not: the server answers 502, the certificate covers another name, or the `noindex` of the staging site went live with the rest. This looks at the public page from outside, as a visitor gets it.

```yaml
name: Deploy
on:
  push:
    branches: [main]

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      # ... your deploy steps ...
      - uses: Beamfar/website-check-action@v1
        with:
          url: https://example.com/
```

A site that is fine is looked at once, and the step takes a few seconds. When something in `fail-on` is broken, the action looks again, because a site can need a moment after a deploy. After the last look the job fails and says what was found. The summary of the run holds a table with every part.

## What can fail the job

| Name | The job fails when |
| --- | --- |
| `down` | the site does not answer, or answers with an error |
| `certificate` | browsers refuse the SSL certificate, or it ends within a week (one issued for less than six weeks: within a sixth of its life) |
| `noindex` | the page asks search engines to leave it out (in the page or in the `X-Robots-Tag` header) |
| `robots` | `robots.txt` blocks the page for Google |
| `redirects` | the address leads around in a circle, or to a place that is not a public website |
| `dns` | the name leads to no server |
| `domain` | the registration of the domain name has ended, or ends within days |

The first four are on unless you set `fail-on`. What you leave out is still checked and shows as a warning. Smaller findings, such as a certificate that ends in two weeks or a page that names another address as its main one, are always warnings.

```yaml
      - uses: Beamfar/website-check-action@v1
        with:
          url: https://example.com/pricing
          fail-on: down, certificate
          wait: 30
```

## Inputs

| Input | Default | What it does |
| --- | --- | --- |
| `url` | required | The public page to check. |
| `fail-on` | `down, certificate, noindex, robots` | Names from the table above, with commas between them, or `never`. |
| `attempts` | `3` | How many times to look before the job fails, 1 to 5. |
| `pause` | `20` | Seconds between two looks, 0 to 300. |
| `wait` | `0` | Seconds before the first look, 0 to 600. |
| `require-answer` | `false` | `true` fails the job when the site could not be checked. |
| `api-url` | `https://api.beamfar.com/check/v1` | Address of the check. |

## Outputs

| Output | What it holds |
| --- | --- |
| `status` | `ok`, `warn`, `fail`, or `unavailable` when the site could not be checked |
| `headline` | the result in one sentence |

The headline can repeat words of the checked page, so give it to a script through `env:`, not inside the script's text:

```yaml
      - uses: Beamfar/website-check-action@v1
        id: site
        with:
          url: https://example.com/
          fail-on: never
      - if: steps.site.outputs.status == 'fail'
        env:
          FOUND: ${{ steps.site.outputs.headline }}
        run: echo "$FOUND"
```

## Good to know

- **One look, from one server in the EU.** It opens the one page that you name, not the whole site. A site that lets in only some countries can look down from there.
- **Limits.** 15 checks a minute, 60 an hour and 240 a day from one network, and 60 an hour of one website. Machines of GitHub share their addresses with the jobs of other people, so now and then there is no answer. Then the job goes on with a warning, unless `require-answer` is `true`.
- **Public pages only.** A private address or `localhost` is refused, and so is an address with a password in it.
- **Privacy.** The action sends the address of the page and nothing else: no code, no secrets, no name of the repository. The address is used for that one check and is not stored.
- **What runs.** One Python file without dependencies ([check_website.py](check_website.py)). It needs Python 3.9 or newer, which the machines of GitHub have.

The same checks answer in a terminal: `curl "https://api.beamfar.com/check/v1/check_website?url=example.com"` ([documentation](https://beamfar.com/docs/api#without-a-key)).

## After the job

This checks once. When the site breaks at three in the morning, no job is running. [Beamfar](https://beamfar.com/?utm_source=github-action) watches a website all day and sends an alert with what changed just before it broke. The Free plan covers one website and needs no card. If you use it, [Beamfar Deploy Marker](https://github.com/Beamfar/github-action) puts each deploy on that timeline.

## License

MIT. Made by [Beamfar](https://beamfar.com/). Questions and problems: [open an issue](https://github.com/Beamfar/website-check-action/issues).
