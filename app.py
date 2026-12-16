import random
import sqlite3
from pathlib import Path
from flask import Flask, g, jsonify, redirect, render_template, request, url_for

app = Flask(__name__)
app.config["DATABASE"] = str(Path(__file__).resolve().parent / "pelada.db")

VALENCIAS = ["ataque", "velocidade", "defesa", "tecnica", "forca"]
LABELS_VALENCIAS = {
    "ataque": "Ataque",
    "velocidade": "Velocidade",
    "defesa": "Defesa",
    "tecnica": "Técnica",
    "forca": "Força",
}
POSICOES = ["Goleiro", "Defensor", "Meia", "Atacante"]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS peladas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS players (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pelada_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            position TEXT NOT NULL DEFAULT 'Meia',
            active INTEGER NOT NULL DEFAULT 1,
            base_rating REAL NOT NULL DEFAULT 2.0,
            ataque REAL NOT NULL DEFAULT 2.0,
            velocidade REAL NOT NULL DEFAULT 2.0,
            defesa REAL NOT NULL DEFAULT 2.0,
            tecnica REAL NOT NULL DEFAULT 2.0,
            forca REAL NOT NULL DEFAULT 2.0,
            UNIQUE(pelada_id, name),
            FOREIGN KEY(pelada_id) REFERENCES peladas(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS votes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pelada_id INTEGER NOT NULL,
            voter_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            ataque INTEGER NOT NULL CHECK(ataque BETWEEN 1 AND 5),
            velocidade INTEGER NOT NULL CHECK(velocidade BETWEEN 1 AND 5),
            defesa INTEGER NOT NULL CHECK(defesa BETWEEN 1 AND 5),
            tecnica INTEGER NOT NULL CHECK(tecnica BETWEEN 1 AND 5),
            forca INTEGER NOT NULL CHECK(forca BETWEEN 1 AND 5),
            created_at TEXT,
            updated_at TEXT,
            UNIQUE(voter_id, target_id),
            FOREIGN KEY(pelada_id) REFERENCES peladas(id) ON DELETE CASCADE,
            FOREIGN KEY(voter_id) REFERENCES players(id) ON DELETE CASCADE,
            FOREIGN KEY(target_id) REFERENCES players(id) ON DELETE CASCADE
        );
        """
    )

    vote_cols = {
        row["name"] for row in db.execute("PRAGMA table_info(votes)").fetchall()
    }
    if "created_at" not in vote_cols:
        db.execute("ALTER TABLE votes ADD COLUMN created_at TEXT")
    if "updated_at" not in vote_cols:
        db.execute("ALTER TABLE votes ADD COLUMN updated_at TEXT")

    db.commit()


@app.before_request
def ensure_db():
    init_db()


def get_peladas():
    db = get_db()
    return [dict(r) for r in db.execute("SELECT * FROM peladas ORDER BY name ASC").fetchall()]


def resolve_pelada_id(requested_id=None, allow_none=False):
    if not requested_id:
        return None if allow_none else None
    db = get_db()
    row = db.execute("SELECT id FROM peladas WHERE id = ?", (requested_id,)).fetchone()
    return row["id"] if row else None


def compute_players_with_stats(pelada_id):
    if not pelada_id:
        return []
    db = get_db()
    players = [
        dict(row)
        for row in db.execute(
            "SELECT * FROM players WHERE pelada_id = ? ORDER BY name ASC",
            (pelada_id,),
        ).fetchall()
    ]
    votes = [
        dict(row)
        for row in db.execute("SELECT * FROM votes WHERE pelada_id = ?", (pelada_id,)).fetchall()
    ]

    stats = []
    for p in players:
        p_votes = [v for v in votes if v.get("target_id") == p["id"]]
        if p_votes:
            attr_avgs = {}
            for attr in VALENCIAS:
                vals_list = [float(v[attr]) for v in p_votes if attr in v and v[attr] is not None]
                if not vals_list and attr == "tecnica":
                    vals_list = [float(v["resistencia"]) for v in p_votes if "resistencia" in v and v["resistencia"] is not None]
                if not vals_list:
                    vals_list = [float(p.get(attr, 2.0))]
                attr_avgs[attr] = round(sum(vals_list) / len(vals_list), 2)
            overall = round(sum(attr_avgs.values()) / len(VALENCIAS), 2)
            vote_count = len(p_votes)
        else:
            attr_avgs = {attr: round(float(p.get(attr, 2.0)), 2) for attr in VALENCIAS}
            overall = round(sum(attr_avgs.values()) / len(VALENCIAS), 2)
            vote_count = 0

        stats.append(
            {
                "id": p["id"],
                "name": p["name"],
                "position": p["position"],
                "active": bool(p["active"]),
                "vote_count": vote_count,
                "attrs": attr_avgs,
                "overall": overall,
            }
        )
    return stats


def balance_teams(players_stats, num_teams=2, players_per_team=5, seed=1):
    unique_map = {}
    for p in players_stats:
        if p["active"] and p["id"] not in unique_map:
            unique_map[p["id"]] = p
    active = list(unique_map.values())

    if len(active) < num_teams:
        return [], 0.0, []

    rng = random.Random(seed)
    shuffled = list(active)
    rng.shuffle(shuffled)

    cap = players_per_team if players_per_team > 0 else len(active)
    teams = [[] for _ in range(num_teams)]
    assigned_ids = set()

    def can_add_to_team(t_idx):
        return len(teams[t_idx]) < cap

    def assign_player(player, preferred_team_idx):
        if player["id"] in assigned_ids:
            return
        order = [preferred_team_idx] + [i for i in range(num_teams) if i != preferred_team_idx]
        for idx in order:
            if can_add_to_team(idx):
                teams[idx].append(player)
                assigned_ids.add(player["id"])
                return

    goleiros = sorted(
        [p for p in shuffled if p["position"] == "Goleiro"],
        key=lambda x: x["overall"],
        reverse=True,
    )
    for idx, gk in enumerate(goleiros):
        assign_player(gk, idx % num_teams)

    for pos in ["Defensor", "Meia", "Atacante"]:
        grupo = sorted(
            [p for p in shuffled if p["position"] == pos and p["id"] not in assigned_ids],
            key=lambda x: x["overall"],
            reverse=True,
        )
        for idx, player in enumerate(grupo):
            round_num = idx // num_teams
            pos_in_round = idx % num_teams
            team_idx = pos_in_round if round_num % 2 == 0 else (num_teams - 1 - pos_in_round)
            assign_player(player, team_idx)

    for player in shuffled:
        if player["id"] not in assigned_ids:
            candidates = [i for i in range(num_teams) if can_add_to_team(i)]
            if candidates:
                best_idx = min(
                    candidates,
                    key=lambda i: (len(teams[i]), sum(x["overall"] for x in teams[i])),
                )
                assign_player(player, best_idx)

    bench = [p for p in shuffled if p["id"] not in assigned_ids]

    def cost(ts):
        sums = [sum(p["overall"] for p in t) for t in ts]
        score_spread = max(sums) - min(sums)

        pos_penalty = 0.0
        for pos in ["Defensor", "Meia", "Atacante"]:
            counts = [sum(1 for p in t if p["position"] == pos) for t in ts]
            pos_penalty += (max(counts) - min(counts)) * 0.9

        return score_spread + pos_penalty

    def score_diff(ts):
        sums = [sum(p["overall"] for p in t) for t in ts]
        return round(max(sums) - min(sums), 2)

    for _ in range(50):
        best_cost = cost(teams)
        best_swap = None
        for t1 in range(num_teams):
            for t2 in range(t1 + 1, num_teams):
                for i, p1 in enumerate(teams[t1]):
                    for j, p2 in enumerate(teams[t2]):
                        if (p1["position"] == "Goleiro") != (p2["position"] == "Goleiro"):
                            continue
                        teams[t1][i], teams[t2][j] = p2, p1
                        c = cost(teams)
                        if c + 1e-6 < best_cost:
                            best_cost = c
                            best_swap = (t1, i, t2, j)
                        teams[t1][i], teams[t2][j] = p1, p2

        if best_swap:
            t1, i, t2, j = best_swap
            teams[t1][i], teams[t2][j] = teams[t2][j], teams[t1][i]
        else:
            break

    seen_final = set()
    formatted = []
    for idx, t in enumerate(teams):
        clean_t = []
        for pl in t:
            if pl["id"] not in seen_final:
                seen_final.add(pl["id"])
                clean_t.append(pl)
        t_sorted = sorted(clean_t, key=lambda x: x["overall"], reverse=True)
        total = round(sum(p["overall"] for p in t_sorted), 2)
        avg = round(total / len(t_sorted), 2) if t_sorted else 0.0
        formatted.append(
            {
                "name": f"Time {idx + 1}",
                "players": t_sorted,
                "total": total,
                "avg": avg,
            }
        )

    return formatted, score_diff(teams), bench


def format_whatsapp_summary(pelada_name, teams, diff, bench=None):
    if not teams:
        return ""
    lines = [f"*{pelada_name.upper()} — TIMES SORTEADOS*", ""]
    for team in teams:
        lines.append(f"*{team['name']}* ({len(team['players'])} jog. | Média: {team['avg']:.2f})")
        for pl in team["players"]:
            lines.append(f"• {pl['name']} ({pl['position']}) — {pl['overall']:.2f}")
        lines.append("")
    if bench:
        lines.append("*Aguardando / Sobras:*")
        for pl in bench:
            lines.append(f"• {pl['name']} ({pl['position']}) — {pl['overall']:.2f}")
        lines.append("")
    lines.append(f"Equilíbrio (diferença entre somas): {diff:.2f}")
    return "\n".join(lines).strip()


@app.route("/", methods=["GET", "POST"])
def index():
    db = get_db()
    pelada_id = resolve_pelada_id(request.values.get("pelada_id", type=int), allow_none=True)

    if request.method == "POST":
        action = request.form.get("action")

        if action == "create_pelada":
            pelada_name = (request.form.get("pelada_name") or "").strip()
            if pelada_name:
                db.execute("INSERT OR IGNORE INTO peladas (name) VALUES (?)", (pelada_name,))
                db.commit()
                created = db.execute("SELECT id FROM peladas WHERE name = ?", (pelada_name,)).fetchone()
                if created:
                    pelada_id = created["id"]

        elif action == "add_player" and pelada_id:
            name = (request.form.get("name") or "").strip()
            position = request.form.get("position") or "Meia"
            vals = {
                attr: max(1.0, min(5.0, float(request.form.get(attr) or 2.0)))
                for attr in VALENCIAS
            }
            base_rating = round(sum(vals.values()) / len(VALENCIAS), 2)
            if name and position in POSICOES:
                db.execute(
                    """
                    INSERT INTO players (
                        pelada_id, name, position, active, base_rating,
                        ataque, velocidade, defesa, tecnica, forca
                    )
                    VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(pelada_id, name) DO UPDATE SET
                        position = excluded.position,
                        active = 1,
                        base_rating = excluded.base_rating,
                        ataque = excluded.ataque,
                        velocidade = excluded.velocidade,
                        defesa = excluded.defesa,
                        tecnica = excluded.tecnica,
                        forca = excluded.forca
                    """,
                    (
                        pelada_id,
                        name,
                        position,
                        base_rating,
                        vals["ataque"],
                        vals["velocidade"],
                        vals["defesa"],
                        vals["tecnica"],
                        vals["forca"],
                    ),
                )
                db.commit()

        elif action == "edit_player" and pelada_id:
            player_id = int(request.form["player_id"])
            name = (request.form.get("name") or "").strip()
            position = request.form.get("position") or "Meia"
            vals = {
                attr: max(1.0, min(5.0, float(request.form.get(attr) or 2.0)))
                for attr in VALENCIAS
            }
            base_rating = round(sum(vals.values()) / len(VALENCIAS), 2)
            if name and position in POSICOES:
                db.execute(
                    """
                    UPDATE players
                    SET name = ?, position = ?, base_rating = ?,
                        ataque = ?, velocidade = ?, defesa = ?, tecnica = ?, forca = ?
                    WHERE id = ? AND pelada_id = ?
                    """,
                    (
                        name,
                        position,
                        base_rating,
                        vals["ataque"],
                        vals["velocidade"],
                        vals["defesa"],
                        vals["tecnica"],
                        vals["forca"],
                        player_id,
                        pelada_id,
                    ),
                )
                db.commit()

        elif action == "delete_player" and pelada_id:
            player_id = int(request.form["player_id"])
            db.execute("DELETE FROM votes WHERE voter_id = ? OR target_id = ?", (player_id, player_id))
            db.execute("DELETE FROM players WHERE id = ? AND pelada_id = ?", (player_id, pelada_id))
            db.commit()

        elif action == "toggle_active" and pelada_id:
            player_id = int(request.form["player_id"])
            row = db.execute(
                "SELECT active FROM players WHERE id = ? AND pelada_id = ?",
                (player_id, pelada_id),
            ).fetchone()
            new_active = 0 if (row and row["active"]) else 1
            db.execute(
                "UPDATE players SET active = ? WHERE id = ? AND pelada_id = ?",
                (new_active, player_id, pelada_id),
            )
            db.commit()

            if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json:
                num_teams = max(2, min(6, int(request.values.get("num_teams", 2))))
                players_per_team = max(0, min(15, int(request.values.get("players_per_team", 5))))
                variant = max(1, int(request.values.get("variant", 1)))
                pelada_row = db.execute("SELECT name FROM peladas WHERE id = ?", (pelada_id,)).fetchone()
                pelada_name = pelada_row["name"] if pelada_row else "Pelada"
                players_stats = compute_players_with_stats(pelada_id)
                teams, diff, bench = balance_teams(
                    players_stats,
                    num_teams=num_teams,
                    players_per_team=players_per_team,
                    seed=variant,
                )
                whatsapp_text = format_whatsapp_summary(pelada_name, teams, diff, bench=bench)
                return jsonify(
                    {
                        "player_id": player_id,
                        "active": bool(new_active),
                        "teams": teams,
                        "bench": bench,
                        "diff": diff,
                        "whatsapp_text": whatsapp_text,
                    }
                )

        return redirect(
            url_for(
                "index",
                pelada_id=pelada_id,
                num_teams=request.args.get("num_teams", 2),
                players_per_team=request.args.get("players_per_team", 5),
                variant=request.args.get("variant", 1),
            )
        )

    peladas = get_peladas()
    current_pelada = next((p for p in peladas if p["id"] == pelada_id), None)

    num_teams = max(2, min(6, int(request.args.get("num_teams", 2))))
    players_per_team = max(0, min(15, int(request.args.get("players_per_team", 5))))
    variant = max(1, int(request.args.get("variant", 1)))

    players_stats = compute_players_with_stats(current_pelada["id"]) if current_pelada else []
    teams, diff, bench = (
        balance_teams(players_stats, num_teams=num_teams, players_per_team=players_per_team, seed=variant)
        if current_pelada
        else ([], 0.0, [])
    )
    whatsapp_text = (
        format_whatsapp_summary(current_pelada["name"], teams, diff, bench=bench)
        if current_pelada
        else ""
    )

    edit_id = request.args.get("edit_id", type=int)
    player_to_edit = next((p for p in players_stats if p["id"] == edit_id), None)

    return render_template(
        "index.html",
        peladas=peladas,
        current_pelada=current_pelada,
        players=players_stats,
        player_to_edit=player_to_edit,
        teams=teams,
        bench=bench,
        diff=diff,
        num_teams=num_teams,
        players_per_team=players_per_team,
        variant=variant,
        posicoes=POSICOES,
        valencias=VALENCIAS,
        labels_valencias_map=LABELS_VALENCIAS,
        labels_valencias=[LABELS_VALENCIAS[v] for v in VALENCIAS],
        whatsapp_text=whatsapp_text,
    )


@app.route("/votar", methods=["GET", "POST"])
def votar():
    db = get_db()
    pelada_id = resolve_pelada_id(request.values.get("pelada_id", type=int), allow_none=True)
    peladas = get_peladas()
    current_pelada = next((p for p in peladas if p["id"] == pelada_id), None)

    players = (
        db.execute(
            "SELECT * FROM players WHERE pelada_id = ? ORDER BY name ASC",
            (current_pelada["id"],),
        ).fetchall()
        if current_pelada
        else []
    )

    voter_id = request.values.get("voter_id", type=int)
    valid_ids = {p["id"] for p in players}
    if voter_id not in valid_ids:
        voter_id = None

    if request.method == "POST" and current_pelada and voter_id:
        for target in players:
            if target["id"] == voter_id:
                continue
            prefix = f"p_{target['id']}_"
            raw_vals = {attr: request.form.get(f"{prefix}{attr}", "") for attr in VALENCIAS}

            if any(v == "" for v in raw_vals.values()):
                db.execute(
                    "DELETE FROM votes WHERE pelada_id = ? AND voter_id = ? AND target_id = ?",
                    (current_pelada["id"], voter_id, target["id"]),
                )
                continue

            vals = {
                attr: max(1, min(5, int(raw_vals[attr])))
                for attr in VALENCIAS
            }

            prev_row = db.execute(
                """
                SELECT ataque, velocidade, defesa, tecnica, forca, created_at
                FROM votes
                WHERE pelada_id = ? AND voter_id = ? AND target_id = ?
                """,
                (current_pelada["id"], voter_id, target["id"]),
            ).fetchone()

            if not prev_row:
                db.execute(
                    """
                    INSERT INTO votes (
                        pelada_id, voter_id, target_id,
                        ataque, velocidade, defesa, tecnica, forca,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'), NULL)
                    """,
                    (
                        current_pelada["id"],
                        voter_id,
                        target["id"],
                        vals["ataque"],
                        vals["velocidade"],
                        vals["defesa"],
                        vals["tecnica"],
                        vals["forca"],
                    ),
                )
            else:
                changed = any(
                    int(prev_row[attr]) != int(vals[attr]) for attr in VALENCIAS
                )
                if changed:
                    db.execute(
                        """
                        UPDATE votes
                        SET ataque = ?, velocidade = ?, defesa = ?, tecnica = ?, forca = ?,
                            created_at = COALESCE(created_at, datetime('now', 'localtime')),
                            updated_at = datetime('now', 'localtime')
                        WHERE pelada_id = ? AND voter_id = ? AND target_id = ?
                        """,
                        (
                            vals["ataque"],
                            vals["velocidade"],
                            vals["defesa"],
                            vals["tecnica"],
                            vals["forca"],
                            current_pelada["id"],
                            voter_id,
                            target["id"],
                        ),
                    )

        db.commit()
        return redirect(url_for("votar", pelada_id=current_pelada["id"], voter_id=voter_id, saved=1))

    all_votes = (
        [
            dict(r)
            for r in db.execute(
                "SELECT * FROM votes WHERE pelada_id = ?",
                (current_pelada["id"],),
            ).fetchall()
        ]
        if current_pelada
        else []
    )

    # Status geral de cada jogador como votante na pelada
    voter_status_map = {}
    for p in players:
        p_given = [v for v in all_votes if v["voter_id"] == p["id"]]
        if not p_given:
            voter_status_map[p["id"]] = None
        elif any(v.get("updated_at") for v in p_given):
            voter_status_map[p["id"]] = "atualizou"
        else:
            voter_status_map[p["id"]] = "votou"

    existing_votes = {}
    if current_pelada and voter_id:
        existing_votes = {
            r["target_id"]: r for r in all_votes if r["voter_id"] == voter_id
        }

    targets = [dict(p) for p in players if p["id"] != voter_id] if voter_id else []

    return render_template(
        "votar.html",
        peladas=peladas,
        current_pelada=current_pelada,
        players=[dict(p) for p in players],
        voter_id=voter_id,
        voter_status_map=voter_status_map,
        targets=targets,
        existing_votes=existing_votes,
        valencias=VALENCIAS,
        labels_valencias=LABELS_VALENCIAS,
        saved=request.args.get("saved") == "1",
    )


if __name__ == "__main__":
    app.run(debug=True)