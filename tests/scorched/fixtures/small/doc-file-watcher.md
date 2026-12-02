# File Watcher

File watchers (inotify, kqueue, ReadDirectoryChangesW) notify when files change. Used for auto-reload, file sync, and build triggers. Can be noisy; debounce events before acting.
