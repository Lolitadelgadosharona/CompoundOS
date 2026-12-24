-- The Mac app: starts CompoundOS, opens the page, and stops it when you quit.
property repo : "@REPO@"
property page : "http://127.0.0.1:3000/"
property logFile : "$HOME/Library/Logs/CompoundOS.log"
global runner, opened

on ready()
	try
		do shell script "/usr/bin/curl -sf -m 3 -o /dev/null http://127.0.0.1:3000/api/health"
		return true
	end try
	return false
end ready

on run
	set runner to ""
	set opened to false
	if ready() then -- already running, for example in a terminal
		open location page
		quit
		return
	end if
	set runner to do shell script "umask 077; mkdir -p \"$HOME/Library/Logs\"; /usr/bin/nohup " & quoted form of (repo & "/scripts/desktop/run.sh") & " $PPID > \"" & logFile & "\" 2>&1 < /dev/null & echo $!"
	display notification "稍等一下，好了会自动打开网页。" with title "正在启动 CompoundOS"
end run

on idle
	if runner is "" then return 5
	try
		do shell script "/bin/kill -0 " & runner
	on error
		set reason to do shell script "/usr/bin/tail -n 5 \"" & logFile & "\""
		set runner to ""
		activate
		display dialog "CompoundOS 没有启动，或者已经停止。" & return & return & reason buttons {"好"} default button 1 with title "CompoundOS" with icon stop
		quit
		return 5
	end try
	if opened then return 5
	if ready() then
		set opened to true
		open location page
		return 5
	end if
	return 1
end idle

on reopen
	if opened then open location page
end reopen
