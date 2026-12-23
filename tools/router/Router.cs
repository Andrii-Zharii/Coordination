// Free routing of several networks in one space (no Revit). Called by tools/route_zone.py, which writes the task and reads the result.
//
// Every network is a tree with fixed terminals and a fixed configuration (which section joins which, with which size); the way of the
// sections and the places of the forks are free. For one network the best tree is found exactly: from the leaves to the root, for every
// place of the space, what it costs to bring the whole branch there. The networks see each other: what lies in the way costs more with
// every round, and places that stay in conflict get dearer for all, until nothing overlaps (negotiated routing).
//
// Level of a section: top of a duct, bottom of a pipe or a tray (so sizes change with a flat top / a flat bottom).
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;

class Box { public double x0, y0, z0, x1, y1, z1; public int axis; public int kind; public int net; public double w = 1; }
class Edge { public int child, parent; public double w, h; public Field f; public List<double[]> path; }
class Node { public int id; public int type; public double x, y, z; public int nx, ny, nz; public List<Edge> kids = new List<Edge>(); }
class Net { public int id, kind, root; public Dictionary<int, Node> nodes = new Dictionary<int, Node>(); public List<Edge> edges = new List<Edge>(); public List<Box> bodies = new List<Box>(); }
class Field { public float[] cost; public byte[] from, jump; }

class Router
{
    static double[] X, Y; static int[] cx, cy; static int[,] col; static int nc; static double[] under, ceil;
    static double[][] Z = new double[3][];                       // levels of kind 0 duct, 1 tray, 2 pipe
    static List<double[][]> rings = new List<double[][]>();
    static List<Net> nets = new List<Net>();
    static List<Box> fixedBoxes = new List<Box>(), history = new List<Box>();
    static Dictionary<string, double> P = new Dictionary<string, double>();
    static double V(string k) { return P[k]; }
    static readonly int[] DX = { 1, -1, 0, 0, 0, 0, 0, 0 }, DY = { 0, 0, 1, -1, 0, 0, 0, 0 }, DZ = { 0, 0, 0, 0, 1, -1, 1, -1 };
    static readonly int[] CLS = { 0, 0, 1, 1, 2, 2, 3, 3 }, SIDE = { 0, 1, 2, 3, 4, 5, 4, 5 };

    static double D(string s) { return double.Parse(s, CultureInfo.InvariantCulture); }

    static void Read(string path)
    {
        foreach (string line in File.ReadLines(path))
        {
            string[] t = line.Split(' ');
            if (t[0] == "P") P[t[1]] = D(t[2]);
            else if (t[0] == "X") X = t.Skip(1).Select(D).ToArray();
            else if (t[0] == "Y") Y = t.Skip(1).Select(D).ToArray();
            else if (t[0] == "Z") Z[int.Parse(t[1])] = t.Skip(2).Select(D).ToArray();
            else if (t[0] == "R") { double[] v = t.Skip(1).Select(D).ToArray(); rings.Add(Enumerable.Range(0, v.Length / 2).Select(i => new[] { v[2 * i], v[2 * i + 1] }).ToArray()); }
            else if (t[0] == "C")
            {
                nc = (t.Length - 1) / 4; cx = new int[nc]; cy = new int[nc]; under = new double[nc]; ceil = new double[nc];
                col = new int[X.Length, Y.Length]; for (int i = 0; i < X.Length; i++) for (int j = 0; j < Y.Length; j++) col[i, j] = -1;
                for (int i = 0; i < nc; i++) { cx[i] = int.Parse(t[1 + 4 * i]); cy[i] = int.Parse(t[2 + 4 * i]); ceil[i] = D(t[3 + 4 * i]); under[i] = D(t[4 + 4 * i]); col[cx[i], cy[i]] = i; }
            }
            else if (t[0] == "F") fixedBoxes.Add(new Box { x0 = D(t[1]), y0 = D(t[2]), z0 = D(t[3]), x1 = D(t[4]), y1 = D(t[5]), z1 = D(t[6]), axis = -1, kind = 9, net = -1 });
            else if (t[0] == "N") nets.Add(new Net { id = int.Parse(t[1]), kind = int.Parse(t[2]), root = int.Parse(t[3]) });
            else if (t[0] == "T") { Net n = nets[nets.Count - 1]; Node a = new Node { id = int.Parse(t[1]), type = int.Parse(t[2]), x = D(t[3]), y = D(t[4]), z = D(t[5]), nx = int.Parse(t[6]), ny = int.Parse(t[7]), nz = int.Parse(t[8]) }; n.nodes[a.id] = a; }
            else if (t[0] == "E") { Net n = nets[nets.Count - 1]; Edge e = new Edge { child = int.Parse(t[1]), parent = int.Parse(t[2]), w = D(t[3]), h = D(t[4]) }; n.edges.Add(e); n.nodes[e.parent].kids.Add(e); }
        }
    }

    static bool Inside(double x, double y)
    {
        bool hit = false;
        foreach (var r in rings) for (int i = 0, j = r.Length - 1; i < r.Length; j = i++)
                if ((r[i][1] > y) != (r[j][1] > y) && x < (r[j][0] - r[i][0]) * (y - r[i][1]) / (r[j][1] - r[i][1]) + r[i][0]) hit = !hit;
        return hit;
    }

    static int Low(double[] a, double v) { int i = Array.BinarySearch(a, v); return i < 0 ? ~i : i; }

    // the body of a section round a point: half sizes in plan for a class of movement, and its bottom and top against the level
    static void Body(int kind, double w, double h, int cls, out double ex, out double ey, out double zb, out double zt)
    {
        ex = cls == 0 ? 0 : cls == 2 ? h / 2 : w / 2; ey = cls == 1 ? 0 : cls == 3 ? h / 2 : w / 2;
        zb = kind == 0 ? -h : 0; zt = kind == 0 ? 0 : h;
    }

    const float BLOCK = 1e6f;

    // what one mm of way costs at every place, for each class of movement (0 along x, 1 along y, 2 / 3 up with the flat side to x / y, 4 a corner)
    static float[][] Map(Net net, double w, double h, double press, List<Box> others)
    {
        int kind = net.kind; double[] zs = Z[kind]; int nz = zs.Length;
        var maps = new float[5][];
        for (int c = 0; c < 5; c++)
        {
            double ex, ey, zb, zt; Body(kind, w, h, c, out ex, out ey, out zb, out zt);
            float[] m = maps[c] = new float[nc * nz];
            for (int i = 0; i < nc; i++)
            {
                double x = X[cx[i]], y = Y[cy[i]], u = under[i], b = ceil[i]; bool ok = true, near = false; double g = V("wall_gap") - 0.5;
                foreach (int sx in new[] { -1, 0, 1 }) foreach (int sy in new[] { -1, 0, 1 })
                    {
                        if (sx != 0 && ex == 0 || sy != 0 && ey == 0) continue;
                        if (!Inside(x + sx * Math.Max(0, ex - 1), y + sy * Math.Max(0, ey - 1))) ok = false;
                        else if ((ex > 0 || ey > 0) && !Inside(x + sx * (ex > 0 ? ex + g : 0), y + sy * (ey > 0 ? ey + g : 0))) near = true;
                    }
                if (ok) for (int k = Low(X, x - ex); k < X.Length && X[k] <= x + ex; k++) for (int l = Low(Y, y - ey); l < Y.Length && Y[l] <= y + ey; l++)
                        { int q = col[k, l]; if (q >= 0) { u = Math.Min(u, under[q]); b = Math.Max(b, ceil[q]); } }
                for (int k = 0; k < nz; k++)
                {
                    double top = zs[k] + zt, bottom = zs[k] + zb; float v = near ? (float)V("near_wall") : 0;
                    if (!ok || top > u + 0.5 || bottom < b - 0.5) { m[i * nz + k] = BLOCK; continue; }
                    double over = bottom - b, gap = u - top;
                    if (over < V("ceiling_min") - 0.5) v += (float)V("low_hard"); else if (over < V("ceiling") - 0.5) v += (float)V("low_soft");
                    if (kind == 0) v += (float)(V("duct_drop") * gap / 100);
                    if (kind == 1) v += (float)(gap < V("over_tray_min") - 0.5 ? V("rule") * 2 : gap < V("over_tray") - 0.5 ? V("rule") : V("tray_drop") * (gap - V("over_tray")) / 100);
                    if (kind == 2) v += (float)(V("pipe_level") * Math.Abs(over - V("ceiling")) / 100);
                    m[i * nz + k] = v;
                }
            }
            foreach (Box o in others)
            {
                double ax = c == 0 ? V("along") : ex, ay = c == 1 ? V("along") : ey;
                double overlap = o.kind == 9 ? BLOCK : o.kind == 8 ? o.w : press;
                Stamp(m, nz, zs, o, ax - 1, ay - 1, zb + 1, zt - 1, (float)overlap);
                if (o.kind >= 8 || c >= 2) continue;
                bool par = o.axis == c;
                double gp = par ? V("gap") : V("cross_gap");
                float r = (float)(par ? V("rule") : V("rule") / 2);
                Box s = new Box { x0 = o.x0, y0 = o.y0, z0 = o.z0, x1 = o.x1, y1 = o.y1, z1 = o.z1 };
                double sx = c == 0 ? ax : ex + gp - 1, sy = c == 1 ? ay : ey + gp - 1, zlo = gp - 1, zhi = gp - 1;
                if (o.axis < 2 && o.axis >= 0)
                {
                    if (o.kind == 1) { zhi = (par ? V("over_tray") : V("tray_cross")) - 1; if (par) zlo = V("under_tray") - 1; }       // the other one is a tray
                    if (kind == 1) { zlo = Math.Max(zlo, (par ? V("over_tray") : V("tray_cross")) - 1); if (par) zhi = Math.Max(zhi, V("under_tray") - 1); }
                }
                Stamp(m, nz, zs, s, sx, sy, zb - zhi, zt + zlo, r);
            }
        }
        return maps;
    }

    // adds v where the body (half sizes ex, ey, from zb to zt) meets the box
    static void Stamp(float[] m, int nz, double[] zs, Box o, double ex, double ey, double zb, double zt, float v)
    {
        int a0 = Low(X, o.x0 - ex), a1 = Low(X, o.x1 + ex), b0 = Low(Y, o.y0 - ey), b1 = Low(Y, o.y1 + ey);
        int k0 = Low(zs, o.z0 - zt), k1 = Low(zs, o.z1 - zb);
        if (k0 >= k1) return;
        for (int i = a0; i < a1; i++) for (int j = b0; j < b1; j++)
            { int q = col[i, j]; if (q < 0) continue; for (int k = k0; k < k1; k++) m[q * nz + k] += v; }
    }

    static int[] next; static float[] far;
    static void Neighbours() { next = new int[nc * 4]; far = new float[nc * 4]; for (int c = 0; c < nc; c++) for (int d = 0; d < 4; d++) { int q = next[c * 4 + d] = Next(c, d); if (q >= 0) far[c * 4 + d] = (float)(Math.Abs(X[cx[q]] - X[cx[c]]) + Math.Abs(Y[cy[q]] - Y[cy[c]])); } }
    static int Next(int c, int d) { int i = cx[c] + DX[d], j = cy[c] + DY[d]; return i < 0 || j < 0 || i >= X.Length || j >= Y.Length ? -1 : col[i, j]; }

    // spreads the cost of a branch over the whole space; start = cost of the branch at every state (place * 8 + direction)
    static Field Spread(Net net, Edge e, float[][] m, float[] start, bool leaf)
    {
        int kind = net.kind, nz = Z[kind].Length; double[] zs = Z[kind]; int ns = nc * nz * 8;
        var f = new Field { cost = new float[ns], from = new byte[ns], jump = new byte[ns] }; for (int i = 0; i < ns; i++) f.cost[i] = INF;
        double size = Math.Max(e.w, e.h);
        double run = kind == 0 ? e.w / 2 + V("duct_run") : kind == 1 ? Math.Max(V("tray_run"), e.w / 2 + V("duct_run")) : Math.Max(V("pipe_run"), 1.5 * e.w);
        double rise = kind == 2 ? Math.Max(V("pipe_rise"), 1.2 * e.w) : kind == 1 ? V("tray_rise") : V("duct_rise");
        double stub = e.w / 2 + V("wall_gap");
        float turn = (float)V(kind == 0 ? "turn_duct" : kind == 1 ? "turn_tray" : "turn_pipe"), up = (float)V(kind == 0 ? "up_duct" : kind == 1 ? "up_tray" : "up_pipe"), len = (float)(1 + size / 1000);
        const float Q = 25f; var buckets = new List<List<int>>();
        Action<int, float> push = (s, v) => { int b = (int)(v / Q); if (b > 400000) return; while (buckets.Count <= b) buckets.Add(null); if (buckets[b] == null) buckets[b] = new List<int>(); buckets[b].Add(s); };
        const int START = 1 << 30;                   // a place where the section begins; the arrival at the same place is another state
        for (int s = 0; s < ns; s++) if (start[s] < 1e8f) push(s | START, start[s]);
        for (int b = 0; b < buckets.Count; b++)
        {
            if (buckets[b] == null) continue;
            for (int n = 0; n < buckets[b].Count; n++)
            {
                int s = buckets[b][n]; bool fresh = (s & START) != 0; if (fresh) s ^= START; float v = fresh ? start[s] : f.cost[s]; if ((int)(v / Q) != b) continue;
                int d = s & 7, p = s >> 3, c = p / nz, k = p % nz;
                for (int t = 0; t < 8; t++)
                {
                    if (kind == 2 && t >= 6) continue;
                    bool straight = t == d;
                    if (!straight)
                    {
                        if (fresh || SIDE[t] == SIDE[d] || SIDE[t] == (SIDE[d] ^ 1)) continue;
                        if (kind != 2 && t >= 4 && d < 4 && (t < 6 ? 0 : 1) != CLS[d]) continue;
                        if (kind != 2 && d >= 4 && t < 4 && CLS[t] != (d < 6 ? 0 : 1)) continue;
                    }
                    double need = straight && !fresh ? 0 : t >= 4 ? rise : fresh && leaf ? stub : run;
                    float w = v; double gone = 0; int q = c, l = k, steps = 0; float[] mm = m[CLS[t]];
                    if (!straight) { w += turn + (t >= 4 || d >= 4 ? up : 0) + Math.Min(BLOCK, m[4][p]) * 100; }
                    float here = mm[q * nz + l]; bool bad = here >= BLOCK && !(fresh && leaf);
                    if (here >= BLOCK) here = 0;
                    while (!bad)
                    {
                        int q2 = q, l2 = l; float dist;
                        if (t < 4) { q2 = next[q * 4 + t]; if (q2 < 0) { bad = true; break; } dist = far[q * 4 + t]; }
                        else { l2 = l + DZ[t]; if (l2 < 0 || l2 >= nz) { bad = true; break; } dist = (float)(zs[1] - zs[0]); }
                        float there = mm[q2 * nz + l2]; if (there >= BLOCK) { bad = true; break; }
                        w += dist * (len + (here + there) / 2); gone += dist; q = q2; l = l2; here = there; steps++;
                        if (gone >= need - 0.5) break;
                        if (steps > 120) { bad = true; break; }
                    }
                    if (bad) continue;
                    int z = (q * nz + l) * 8 + t;
                    if (w < f.cost[z] - 0.01f) { f.cost[z] = w; f.from[z] = (byte)(d | (fresh ? 8 : 0)); f.jump[z] = (byte)steps; push(z, w); }
                }
            }
            buckets[b] = null;
        }
        return f;
    }

    static readonly float INF = 1e9f; static bool debug; static System.Diagnostics.Stopwatch clock = System.Diagnostics.Stopwatch.StartNew();

    static float[] Leaf(Net net, Node a, Edge e)
    {
        int nz = Z[net.kind].Length; var v = new float[nc * nz * 8]; for (int i = 0; i < v.Length; i++) v[i] = INF;
        foreach (var s in Places(net, a, e)) v[s.Item1] = Math.Min(v[s.Item1], s.Item2);
        return v;
    }

    // where a terminal may stand: at its place, or moved a little along the wall / in height (which costs)
    static List<Tuple<int, float>> Places(Net net, Node a, Edge e)
    {
        int nz = Z[net.kind].Length; double[] zs = Z[net.kind]; var r = new List<Tuple<int, float>>();
        double level = net.kind == 0 ? a.z + e.h / 2 : a.z - e.h / 2;
        for (int c = 0; c < nc; c++)
        {
            double dx = Math.Abs(X[cx[c]] - a.x), dy = Math.Abs(Y[cy[c]] - a.y);
            if (a.nz != 0 ? dx > 0.6 || dy > 0.6 : (a.nx != 0 && a.type == 1 ? dx > 0.6 : dx > V("move")) || (a.ny != 0 && a.type == 1 ? dy > 0.6 : dy > V("move"))) continue;
            if (a.nz != 0) { int k = a.nz < 0 ? 0 : nz - 1; while (k >= 0 && k < nz && (a.nz < 0 ? zs[k] - (net.kind == 0 ? e.h : 0) < ceil[c] - 1 : zs[k] + (net.kind == 0 ? 0 : e.h) > under[c] + 1)) k += a.nz < 0 ? 1 : -1; if (k >= 0 && k < nz) { r.Add(Tuple.Create((c * nz + k) * 8 + (a.nz < 0 ? 4 : 5), 0f)); if (net.kind != 2) r.Add(Tuple.Create((c * nz + k) * 8 + (a.nz < 0 ? 6 : 7), 0f)); } continue; }
            for (int k = 0; k < nz; k++)
            {
                double dz = Math.Abs(zs[k] - level); if (dz > V("move_up") + 15) continue; if (dz <= 15.01) dz = 0;
                int d = a.nx > 0 ? 1 : a.nx < 0 ? 0 : a.ny > 0 ? 3 : 2;                  // away from the wall, into the zone
                r.Add(Tuple.Create((c * nz + k) * 8 + d, (float)((dx + dy + dz) * V("move_cost") + (dx + dy > 0.6 ? 100 : 0) + (dz > 0 ? 100 : 0))));
            }
        }
        return r;
    }

    // the branches that meet in a fork: for each place and direction in which the common section goes on
    static float[] Join(Net net, Node a, Edge parent)
    {
        int nz = Z[net.kind].Length, ns = nc * nz * 8; var v = new float[ns]; var how = new byte[ns];
        var x = a.kids[0].f.cost; var y = a.kids.Count > 1 ? a.kids[1].f.cost : null; int nd = net.kind == 2 ? 6 : 8;
        Parallel.For(0, nc, new ParallelOptions { MaxDegreeOfParallelism = 8 }, c =>
        {
            for (int k = 0; k < nz; k++)
            {
                int s = (c * nz + k) * 8; for (int g = 0; g < 8; g++) v[s + g] = INF;
                for (int i = 0; i < nd; i++)
                {
                    if (x[s + i] > 1e8f) continue;
                    if (y == null) { v[s + i] = x[s + i]; how[s + i] = (byte)(i * 8); continue; }
                    for (int j = 0; j < nd; j++)
                    {
                        if (y[s + j] > 1e8f) continue;
                        int p = SIDE[i] ^ 1, q = SIDE[j] ^ 1; if (p == q) continue;                       // sides the two branches come from
                        float w = x[s + i] + y[s + j];
                        for (int g = 0; g < nd; g++)
                        {
                            int o = SIDE[g]; if (o == p || o == q) continue;
                            if (p / 2 != q / 2 && p / 2 != o / 2 && q / 2 != o / 2) continue;           // three ways that do not lie in one tee
                            if (w < v[s + g]) { v[s + g] = w; how[s + g] = (byte)(i * 8 + j); }
                        }
                    }
                }
            }
        });
        if (parent != null) forks[parent] = how;
        return v;
    }
    static System.Collections.Concurrent.ConcurrentDictionary<Edge, byte[]> forks = new System.Collections.Concurrent.ConcurrentDictionary<Edge, byte[]>();

    static void Solve(Net net, Node a, Dictionary<string, float[][]> maps)
    {
        Parallel.ForEach(a.kids, new ParallelOptions { MaxDegreeOfParallelism = 8 }, e =>
        {
            Node b = net.nodes[e.child]; bool leaf = b.kids.Count == 0;
            if (!leaf) Solve(net, b, maps);
            float[] start = leaf ? Leaf(net, b, e) : Join(net, b, e);
            if (!leaf) foreach (Edge k in b.kids) k.f.cost = null;
            e.f = Spread(net, e, maps[Key(e)], start, leaf);
            if (debug) { int ok = 0; for (int i = 0; i < e.f.cost.Length; i++) if (e.f.cost[i] < 1e8f) ok++; Console.WriteLine("   section {0}-{1} {2}x{3}: reaches {4}, {5:0.0} s", e.child, e.parent, e.w, e.h, ok, clock.Elapsed.TotalSeconds); }
        });
    }
    static string Key(Edge e) { return e.w.ToString(CultureInfo.InvariantCulture) + "x" + e.h.ToString(CultureInfo.InvariantCulture); }

    static float Route(Net net, double press)
    {
        var others = new List<Box>(fixedBoxes); foreach (Net o in nets) if (o != net) others.AddRange(o.bodies); others.AddRange(history);
        var maps = new System.Collections.Concurrent.ConcurrentDictionary<string, float[][]>();
        Parallel.ForEach(net.edges.GroupBy(Key).Select(g => g.First()), e => { maps[Key(e)] = Map(net, e.w, e.h, press, others); });
        if (debug) Console.WriteLine("   maps {0:0.0} s", clock.Elapsed.TotalSeconds); Node root = net.nodes[net.root]; Solve(net, root, maps.ToDictionary(k => k.Key, k => k.Value));
        Edge top = root.kids[0]; int best = -1; float cost = INF; int nz = Z[net.kind].Length;
        foreach (var s in Places(net, root, top))
            for (int d = 0; d < 8; d++)
            {
                int st = (s.Item1 & ~7) + d; if (SIDE[d] != (SIDE[s.Item1 & 7] ^ 1) && root.type != 2) continue;      // it leaves through the wall
                float v = top.f.cost[st] + s.Item2; if (v < cost) { cost = v; best = st; }
            }
        if (best < 0) { Console.WriteLine("  no way for net " + net.id); return INF; }
        net.bodies.Clear(); Trace(net, top, best);
        foreach (Edge e in net.edges) e.f = null; forks.Clear();
        return cost;
    }

    static double[] At(int kind, int s) { int nz = Z[kind].Length, p = s >> 3; return new[] { X[cx[p / nz]], Y[cy[p / nz]], Z[kind][p % nz] }; }

    static void Trace(Net net, Edge e, int s)
    {
        int nz = Z[net.kind].Length; var pts = new List<double[]>(); pts.Add(At(net.kind, s)); int last = s & 7;
        while (true)
        {
            int d = s & 7, n = e.f.jump[s], c = (s >> 3) / nz, k = (s >> 3) % nz, back = e.f.from[s];
            for (int i = 0; i < n; i++) if (d < 4) c = col[cx[c] - DX[d], cy[c] - DY[d]]; else k -= DZ[d];
            s = (c * nz + k) * 8 + (back & 7);
            if ((back & 7) != d) pts.Add(At(net.kind, s));
            if ((back & 8) != 0) break;
        }
        double[] end = At(net.kind, s); double[] was = pts[pts.Count - 1];
        if (Math.Abs(end[0] - was[0]) + Math.Abs(end[1] - was[1]) + Math.Abs(end[2] - was[2]) > 0.1) pts.Add(end);
        e.path = pts;
        Bodies(net, e);
        Node b = net.nodes[e.child]; if (b.kids.Count == 0) return;
        int h = forks[e][s];
        Trace(net, b.kids[0], (s & ~7) + h / 8);
        if (b.kids.Count > 1) Trace(net, b.kids[1], (s & ~7) + h % 8);
    }

    static void Bodies(Net net, Edge e)
    {
        for (int i = 1; i < e.path.Count; i++)
        {
            double[] a = e.path[i - 1], b = e.path[i];
            int axis = Math.Abs(a[0] - b[0]) > 0.1 ? 0 : Math.Abs(a[1] - b[1]) > 0.1 ? 1 : 2; int cls = axis;
            if (axis == 2) { double[] o = i > 1 ? e.path[i - 2] : i + 1 < e.path.Count ? e.path[i + 1] : a; cls = Math.Abs(o[1] - a[1]) > 0.1 || Math.Abs(o[1] - b[1]) > 0.1 ? 3 : 2; }
            double ex, ey, zb, zt; Body(net.kind, e.w, e.h, cls, out ex, out ey, out zb, out zt);
            // a corner takes the full width on both ways
            double p0 = i > 1 ? e.w / 2 : 0, p1 = i + 1 < e.path.Count ? e.w / 2 : 0; double lo, hi;
            var x = new Box { axis = axis, kind = net.kind, net = net.id, x0 = Math.Min(a[0], b[0]) - ex, x1 = Math.Max(a[0], b[0]) + ex, y0 = Math.Min(a[1], b[1]) - ey, y1 = Math.Max(a[1], b[1]) + ey, z0 = Math.Min(a[2], b[2]) + zb, z1 = Math.Max(a[2], b[2]) + zt };
            if (axis == 0) { lo = a[0] < b[0] ? p0 : p1; hi = a[0] < b[0] ? p1 : p0; x.x0 -= lo; x.x1 += hi; }
            if (axis == 1) { lo = a[1] < b[1] ? p0 : p1; hi = a[1] < b[1] ? p1 : p0; x.y0 -= lo; x.y1 += hi; }
            net.bodies.Add(x);
        }
    }

    static int Clashes(bool keep, HashSet<Net> bad)
    {
        int n = 0;
        for (int i = 0; i < nets.Count; i++) for (int j = i + 1; j < nets.Count; j++)
                foreach (Box a in nets[i].bodies) foreach (Box b in nets[j].bodies)
                    {
                        double x0 = Math.Max(a.x0, b.x0), x1 = Math.Min(a.x1, b.x1), y0 = Math.Max(a.y0, b.y0), y1 = Math.Min(a.y1, b.y1), z0 = Math.Max(a.z0, b.z0), z1 = Math.Min(a.z1, b.z1);
                        if (x1 - x0 < 1 || y1 - y0 < 1 || z1 - z0 < 1) continue;
                        n++; bad.Add(nets[i]); bad.Add(nets[j]);
                        if (keep) history.Add(new Box { x0 = x0, x1 = x1, y0 = y0, y1 = y1, z0 = z0, z1 = z1, kind = 8, axis = -1, net = -2, w = V("history") });
                    }
        return n;
    }

    static void Write(string path)
    {
        using (var w = new StreamWriter(path)) foreach (Net n in nets) foreach (Edge e in n.edges)
                    w.WriteLine(string.Format("{0} {1} {2} {3}", n.id, e.child, e.parent, string.Join(" ", (e.path ?? new List<double[]>()).SelectMany(p => p).Select(v => v.ToString("0.0", CultureInfo.InvariantCulture)))));
    }

    // no clashes any more: every network once more, with the others as they stand now; it can only get simpler
    static void Polish(string path, int rounds)
    {
        history.Clear(); var last = new Dictionary<Net, float>();
        for (int r = 0; r < rounds; r++)
        {
            bool better = false;
            foreach (Net n in nets)
            {
                var bodies = new List<Box>(n.bodies); var paths = n.edges.Select(e => e.path).ToList();
                float cost = Route(n, V("press_max")); int c = Clashes(false, new HashSet<Net>());
                if (c > 0 || cost >= INF) { n.bodies = bodies; for (int i = 0; i < paths.Count; i++) n.edges[i].path = paths[i]; continue; }
                if (!last.ContainsKey(n) || cost < last[n] - 50) better = true;
                last[n] = cost;
            }
            Console.WriteLine("polish {0}: cost {1:0}, {2:0} s", r + 1, last.Values.Sum(), clock.Elapsed.TotalSeconds); Console.Out.Flush();
            Write(path); if (!better) break;
        }
    }

    static void Main(string[] args)
    {
        Read(args[0]); Neighbours(); int rounds = int.Parse(args[2]); debug = args.Length > 3; if (debug && args[3] != "all") nets = nets.Where(n => args[3].Split(',').Contains(n.id.ToString())).ToList();
        Console.WriteLine("places {0}, networks {1}, sections {2}", nc * Z[0].Length, nets.Count, nets.Sum(n => n.edges.Count));
        double press = V("press"); int least = int.MaxValue; var todo = new HashSet<Net>(nets);
        for (int r = 0; r < rounds; r++)
        {
            double cost = 0;
            foreach (Net n in nets) { if (!todo.Contains(n)) continue; cost += Route(n, press); }
            var bad = new HashSet<Net>(); int c = Clashes(true, bad);
            Console.WriteLine("round {0}: clashes {1} in {2} networks, press {3:0.#}, {4:0} s", r + 1, c, bad.Count, press, clock.Elapsed.TotalSeconds); Console.Out.Flush();
            if (c < least) { least = c; Write(args[1]); }
            if (c == 0) { Polish(args[1], (int)V("polish")); break; }
            press = Math.Min(press * V("press_grow"), V("press_max"));
            todo = r < 2 ? new HashSet<Net>(nets) : bad;
        }
        Console.WriteLine("best " + least);
    }
}
