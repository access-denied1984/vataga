# 6. The app is built before it is installed

## Context

The owner works in the app on a phone and on a computer. It has many screens made of the same parts: rows, questions, sheets, lists
that are put in order by hand. Its look has to change without a change of the parts. An engine is installed and updated from git,
and nobody should need node on the machine that runs it. A phone does not get the page from the engine: the engine's public address
serves the API only, and the page stands on a site of its own. Many tasks change the app at once.

## Decision

The app is written in React and TypeScript. Its parts stand on React Aria Components, which bring the behaviour (keyboard, screen
reader, focus, menus, sheets) and no look. Dragging in a list is our own: theirs rests on the browser's, which does not start with a
finger everywhere. The look is a set of named values: colours, text sizes, spacing. A part uses the
names only, and a theme gives the values.

The repository holds the source. The branch `release` holds the source and the built files, and it is the branch an engine is installed
from unless its owner names another. Only one job writes that branch, whatever started it: it takes a commit whose checks passed,
builds the app, commits the result and puts the same files on the site for phones. A release names the commit it was made from, and
the checks of that commit count for the release.

The app has an address of its own, `/app/`, on the engine and on the site, beside the current page until it replaces it. It loads
nothing from other sites, except the script of Telegram in the copy on the site, without which Telegram does not sign the owner in.

The site and an engine can be of different releases. The app asks the engine for its version and says so when the engine is too old
for it, instead of failing on the first call.

The types of the API are made from its schema. A check fails when they differ, so a change of the API that the app does not know is
seen before it is delivered.

## Considered options

- **Web pages without a build.** Nothing to install, but every shared part and its states are kept by hand, and nothing checks the
  shapes of the API.
- **Web components with a ready look.** Quick to start, but the look is theirs, and a theme of our own fights it in every part.
- **The built files kept beside the source.** Any commit can be installed, but two tasks that change the app always conflict in files
  nobody reads.
- **Building on the owner's machine.** The repository stays clean, but every machine needs node and an update can fail on the network.

## Consequences

- A fix is no longer pushed onto `release` by hand: the job is started for its commit.
- An engine that runs a commit outside of a release has no built app. Who develops the app builds it, and the engine says plainly that
  the app is not built instead of showing an empty page.
- A release that cannot build the app is not made.
- The parts are seen and tested apart from the engine, on answers checked against the schema.
- React and the parts under it are a dependency to keep up to date.
