# The README's recording: code changes, the commit is blocked, the note is corrected, the commit passes.
# Run it through build.sh, which makes the throwaway project it plays in and exports DEMO_DIR and DEMO_BIN.

Output demo.gif

Require git
Set Shell "bash"
Set FontSize 16
Set Width 1200
Set Height 640
Set Padding 20
Set Margin 18
Set MarginFill "#1d4f91"
Set WindowBar Colorful
Set WindowBarSize 32
Set BorderRadius 10
Set Framerate 20
Set PlaybackSpeed 1.0
Set TypingSpeed 34ms
Set Theme { "name": "asbuilt", "background": "#0f1b2d", "foreground": "#dbe6f3", "cursor": "#8ec5ff", "selection": "#2a3b4f", "black": "#1b2735", "red": "#ff8a80", "green": "#8be0a4", "yellow": "#f0c869", "blue": "#8ec5ff", "magenta": "#d2a8ff", "cyan": "#7fd6dc", "white": "#c9d4df", "brightBlack": "#7d8ea3", "brightRed": "#ffa198", "brightGreen": "#aff5b4", "brightYellow": "#f8e3a1", "brightBlue": "#a5d6ff", "brightMagenta": "#e2c5ff", "brightCyan": "#a8eef0", "brightWhite": "#f0f6fc" }

# Off camera: the prompt, and the note, so that the first frame (all that some readers see) says something.
Hide
Type `cd "$DEMO_DIR" && export PATH="$DEMO_BIN:$PATH" && PS1='\[\e[34m\]shop\[\e[0m\] \$ ' && clear`
Enter
Sleep 700ms
Type "cat docs/vault/Modules/Sessions.md"
Enter
Sleep 500ms
Show

# 1. What the note says.
Sleep 3s

# 2. The code changes.
Type "sed -i.old 's/ttl=900/ttl=3600/' src/shop/sessions.py"
Sleep 300ms
Enter
Sleep 1.2s

# 3. The commit stops.
Type `git commit -am "Stay signed in for an hour"`
Sleep 300ms
Enter
Sleep 7.5s

# 4. The note is corrected.
Type "sed -i.old 's/15 minutes/an hour/' docs/vault/Modules/Sessions.md"
Sleep 300ms
Enter
Sleep 1.2s

# 5. The same commit goes through, note and code together.
Type `git commit -am "Stay signed in for an hour"`
Sleep 300ms
Enter
Sleep 4.5s
