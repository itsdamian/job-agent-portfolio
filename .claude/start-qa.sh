#!/bin/zsh
# 在獨立 worktree 啟動 job-qa session（第一次執行會建立 worktree）
REPO=${0:A:h:h}
WT=$REPO/.claude/worktrees/job-qa
[ -d $WT ] || git -C $REPO worktree add --detach $WT main
cd $WT
claude --agent job-qa -n job-qa --model opus "你是 job-qa。先讀你的 agent 規則與 specs/job-agent/spec.md，然後回報 team lead 你已就緒，等待指派。"
