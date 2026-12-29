<p align="center">
  <img src="docs/banner.png" alt="Keel: your Moodle, filed in study order" width="100%">
</p>

<p align="center">
  <a href="#install"><b>Install</b></a> ·
  <a href="#features"><b>Features</b></a> ·
  <a href="#getting-started"><b>Getting started</b></a> ·
  <a href="#privacy-and-security"><b>Privacy &amp; security</b></a> ·
  <a href="https://github.com/jotapefernandes/keel/releases"><b>Releases</b></a>
</p>

Keel is a macOS app that copies your Moodle course files into numbered folders, one per semester, tells you what is new and never overwrites an old version. The interface is available in English and Portuguese.

*Keel is not an official Moodle product and is not affiliated with any school.*

## Install

Requires macOS 14 or later. Paste in Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/jotapefernandes/keel/main/install.sh | bash
```

The app is built on your own Mac and installed in `~/Applications`. If Apple's Command Line Tools are missing, their installer opens; run the command again when it finishes.

## Features

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/app-dark.png">
    <img src="docs/app-light.png" alt="Keel home screen with a summary and the latest files" width="100%">
  </picture>
</p>

| | |
|---|---|
| **Study order** | Folders and files are numbered as they appear on the course page. |
| **Nothing gets lost** | A changed file arrives as a second file, marked as a new version. |
| **Notifications** | New files, new versions and announcements. |
| **Timeline** | A single index of everything, opened in your browser. |
| **Enrolment finder** | Every course on your Moodle, by name or teacher, showing whether you can enrol yourself. |
| **File search** | Filter by course or by who uploaded it. |
| **Built-in guide** | First steps, a guided tour and search. |

### Courses by semester

Finished courses move to their own group. Your school calendar decides when a course is over, and you can override it from the course menu: **⋯ → Status**. To reduce clutter, **⋯ → Hide from list** tucks a course under *Hidden* without deleting its files.

<img src="docs/courses.png" alt="Courses split into in progress and finished" width="100%">

### Schedule

Classes, rooms and upcoming exams, read from your school calendar link or from the Mac calendar.

<img src="docs/agenda.png" alt="Schedule with upcoming exams and classes" width="100%">

### Menu bar

<img src="docs/menu.png" alt="Menu bar panel in light mode, dark mode and while syncing" width="100%">

<p align="center"><sub>All screenshots use made-up courses and people.</sub></p>

## Getting started

1. **Connect.** Enter your Moodle address and click **Sign in to Moodle**. Sign-in happens in a system window. Your Moodle needs the mobile app service enabled.
2. **Choose.** Check the courses you want under **My courses**.
3. **Sync.** By hand, or automatically while the app is open.

<details>
<summary><b>Courses you are not enrolled in</b></summary>
<br>
Off by default. When on, Keel looks for courses open to guests without a password. This sends many requests to your school's server, so check its acceptable-use rules first.
</details>

## Privacy and security

- Keel only reads from Moodle. The access token is stored in the Mac Keychain.
- Nothing is sent to any other server, except the update check against GitHub and, if you turn it on, the request for your school calendar link.
- The calendar link is personal and stored in the Keychain. The Mac calendar is only read, and only with your permission.
- Course `.svg` images and `.xhtml` pages are saved with `.txt` appended, because a browser would run their scripts. Downloaded `.html` pages run no scripts and only embed YouTube, Vimeo and Dailymotion videos.
- Keel checks for a new version on launch and every 6 hours, builds it on your Mac and reopens. You can turn this off in **Settings**.
- Automatic updates require a tag signed with a key listed in `release_signers`. **The one-line installer above has no such guarantee**: it runs whatever is in this repository.

## Development

```bash
/usr/bin/python3 -m unittest
```

## License

[MIT](LICENSE)
