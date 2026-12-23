import sys, time; sys.path.insert(0, r"D:\Jarvis")
import numpy as np, torch
torch.manual_seed(3); torch.set_num_threads(6); T0 = time.time(); W = 10
d = np.load("features.npz", allow_pickle=True); X, meta, test = [[r for r in d[n] if r is not None] for n in ("X", "meta", "test")]
end = lambda i: (8 * i + 76) * 0.01 + 0.02  # when the last sound inside embedding i happened
pos, neg, own = [], [], []
rng = np.random.default_rng(0)
for E, (echo, ends) in zip(X, meta):
    E = np.asarray(E, np.float32).reshape(-1, 96); t = end(np.arange(len(E))); ends = np.array(ends)
    for i in range(W - 1, len(E)):
        gap = t[i] - ends if len(ends) else np.array([9e9])
        if ((gap > -0.05) & (gap < 0.26)).any(): pos.append(E[i - W + 1:i + 1])
        elif not ((gap > -0.25) & (gap < 0.8)).any(): neg.append(E[i - W + 1:i + 1])
pos, neg = np.stack(pos), np.stack(neg); print("windows", pos.shape, neg.shape, round(time.time() - T0), "s", flush=True)
mu, sd = neg.mean((0, 1)), neg.std((0, 1)) + 1e-3
P, N = [torch.tensor((a - mu) / sd, dtype=torch.float32) for a in (pos, neg)]
net = torch.nn.Sequential(torch.nn.Flatten(), torch.nn.Dropout(0.3), torch.nn.Linear(W * 96, 48), torch.nn.LayerNorm(48), torch.nn.ReLU(),
                          torch.nn.Dropout(0.3), torch.nn.Linear(48, 24), torch.nn.ReLU(), torch.nn.Linear(24, 1))
opt = torch.optim.AdamW(net.parameters(), 1.5e-3, weight_decay=0.02); hard = torch.arange(len(N)); steps = 2600
sched = torch.optim.lr_scheduler.OneCycleLR(opt, 3e-3, total_steps=steps); lossf = torch.nn.BCEWithLogitsLoss(reduction="none")
for s in range(steps):
    if s and s % 400 == 0:  # concentrate on the negatives it still finds convincing
        net.eval()
        with torch.no_grad(): score = torch.cat([net(c).squeeze(1) for c in N.split(20000)])
        hard = score.topk(max(4000, len(N) // 20)).indices; net.train()
    n = torch.cat([N[torch.randint(len(N), (384,))], N[hard[torch.randint(len(hard), (256,))]]]); p = P[torch.randint(len(P), (256,))]
    x = torch.cat([p, n]); x = x + torch.randn_like(x) * 0.12; y = torch.cat([torch.ones(len(p)) * 0.98, torch.zeros(len(n))])
    loss = (lossf(net(x).squeeze(1), y) * torch.where(y > 0, 1.0, 1.0 + 3.0 * s / steps)).mean()
    opt.zero_grad(); loss.backward(); opt.step(); sched.step()
net.eval(); print("trained", round(time.time() - T0), "s loss", round(float(loss), 4), flush=True)
def run(E):
    E = (np.asarray(E, np.float32).reshape(-1, 96) - mu) / sd; w = np.lib.stride_tricks.sliding_window_view(E, (W, 96))[:, 0]
    with torch.no_grad(): return torch.sigmoid(torch.cat([net(torch.tensor(c.copy())).squeeze(1) for c in np.array_split(w, len(w) // 20000 + 1)])).numpy()
val = np.load("val.npy", mmap_mode="r"); hours = len(val) * 0.08 / 3600
v = run(val)
def events(p, th): on = np.flatnonzero(p > th); return 0 if not len(on) else 1 + int((np.diff(on) > 12).sum())
quiet = [run(q).max() for _, _, q, _ in test]; talk = [run(e).max() for _, _, _, e in test]; en = [i for i, r in enumerate(test) if r[0][0] in "abh"]
print(f"real life test set: {hours:.1f} hours; unseen voices {len(test)}, of which English or Hindi {len(en)}")
for th in (0.3, 0.5, 0.7, 0.8, 0.9, 0.95):
    print(f"threshold {th}: heard in quiet {np.mean(np.array(quiet)[en] > th):.0%} (all {np.mean(np.array(quiet) > th):.0%})  while talking {np.mean(np.array(talk)[en] > th):.0%} (all {np.mean(np.array(talk) > th):.0%})  false per hour {events(v, th) / hours:.2f}")
print("missed while talking at 0.7:", [test[i][0] for i in en if talk[i] <= 0.7])
out = {f"w{i}": m.weight.detach().numpy().astype(np.float16) for i, m in enumerate([net[2], net[6], net[8]])}
out |= {f"b{i}": m.bias.detach().numpy().astype(np.float32) for i, m in enumerate([net[2], net[6], net[8]])}
np.savez_compressed("jarvis_wake.npz", mu=mu, sd=sd, lw=net[3].weight.detach().numpy(), lb=net[3].bias.detach().numpy(), **out)
import os; print("saved", os.path.getsize("jarvis_wake.npz") // 1024, "KB", round(time.time() - T0), "s")
