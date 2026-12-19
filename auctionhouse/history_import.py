"""Opt-in offline RaidWatch v0.1.9 history importer. No API credentials or jobs.

Run with python -m auctionhouse.history_import --source-dsn-file /run/... [--apply].
Default is a read-only inventory. The source must use a read-only DB role.
"""
import argparse
from pathlib import Path
from psycopg import connect, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from . import settings
from .views import official_url

# Explicit historical columns, never configuration, scheduled jobs, budget or credentials.
COLUMNS = {
    "snapshots": "id market observed_at source_at fingerprint",
    "prices": "snapshot_id item_id units listings minimum market maximum mad p10 p90 cheap_units depth20",
    "recipe_quotes": "snapshot_id item_id recipe_signature variants",
    "analyses": "market kind target snapshot_id provider model created_at payload",
    "news": "source_key revision topic title url published_at observed_at body",
    "news_deltas": "source_key revision novel_body relations",
    "news_reviews": "market source_key revision created_at payload",
    "events": "id market source_key revision topic event_type announced_at effective_at effective_confirmed prediction provider model created_at",
    "event_checks": "event_id stage due_at completed_at result ai_review review_provider review_model",
}
KEYS = {
    "prices": ("snapshot_id","item_id"),"recipe_quotes":("snapshot_id","item_id"),
    "analyses":("market","kind","target","snapshot_id","provider","model"),
    "news":("source_key","revision"),"news_deltas":("source_key","revision"),
    "news_reviews":("market","source_key","revision"),"events":("market","source_key","revision"),
    "event_checks":("event_id","stage"),
}
JSON_FIELDS={"variants","payload","relations","prediction","result","ai_review"}


def source_query(table,market):
    columns=sql.SQL(",").join(sql.Identifier("t",c) for c in COLUMNS[table].split())
    base=sql.SQL("SELECT {} FROM {} t").format(columns,sql.Identifier(table))
    if table in {"prices","recipe_quotes"}:
        base+=sql.SQL(" JOIN snapshots s ON s.id=t.snapshot_id WHERE s.market=%s")
    elif table=="event_checks":
        base+=sql.SQL(" JOIN events e ON e.id=t.event_id WHERE e.market=%s")
    elif table in {"snapshots","analyses","events","news_reviews"}:
        base+=sql.SQL(" WHERE t.market=%s")
    else:
        return base,()
    return base,(market,)


def source_rows(source,table,market):
    query,params=source_query(table,market)
    # Stream large historical datasets without materializing every price row.
    with source.cursor(name="ah_import_"+table,row_factory=dict_row) as cursor:
        cursor.execute(query,params)
        cursor.itersize=1000
        yield from cursor


def inventory(source,market):
    counts={}
    for table in COLUMNS:
        query,params=source_query(table,market)
        counts[table]=source.execute(sql.SQL("SELECT count(*) FROM ({}) rows").format(query),params).fetchone()[0]
    return counts


def insert_exact(target,table,row):
    """Match immutable natural keys. Divergent history aborts, never overwrite."""
    columns=tuple(row)
    keys=KEYS[table]
    where=sql.SQL(" AND ").join(sql.SQL("{} IS NOT DISTINCT FROM %s").format(sql.Identifier(k)) for k in keys)
    name=sql.Identifier("ah_"+table)
    existing=target.execute(sql.SQL("SELECT {} FROM {} WHERE {}").format(
        sql.SQL(",").join(map(sql.Identifier,columns)),name,where),tuple(row[k] for k in keys)).fetchone()
    if existing is not None:
        if tuple(existing)!=tuple(row.values()):
            raise ValueError("Divergent existing AH history: "+table)
        return False
    values=tuple(Jsonb(v) if k in JSON_FIELDS and v is not None else v for k,v in row.items())
    target.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(name,
        sql.SQL(",").join(map(sql.Identifier,columns)),sql.SQL(",").join(sql.Placeholder()*len(columns))),values)
    return True


def snapshot_id(target,row):
    keys=("market","observed_at","source_at","fingerprint")
    values=tuple(row[k] for k in keys)
    matching=target.execute("""SELECT id FROM ah_snapshots WHERE market=%s AND observed_at=%s
        AND source_at IS NOT DISTINCT FROM %s AND fingerprint=%s""",values).fetchall()
    if len(matching)>1:
        raise ValueError("Ambiguous existing AH snapshot")
    if matching:
        return matching[0][0],False
    return target.execute("""INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint)
        VALUES (%s,%s,%s,%s) RETURNING id""",values).fetchone()[0],True


def import_history(source,target,market):
    """Call in one target transaction with exclusive import/capture locks."""
    if market not in {"%s:%s:%s" % value[:3] for value in settings.MARKETS.values()}:
        raise ValueError("Unsupported AH import market")
    target.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("guildwatch:ah:capture:"+market,))
    counts={table:0 for table in COLUMNS}
    snapshots,events={},{}
    for table in COLUMNS:
        for record in source_rows(source,table,market):
            row=dict(record)
            if table=="snapshots":
                if row["source_at"] is not None and row["source_at"].timestamp()>row["observed_at"].timestamp()+300:
                    raise ValueError("Invalid source snapshot timestamp")
                source_id=row.pop("id")
                ident,added=snapshot_id(target,row)
                snapshots[source_id]=ident
            else:
                if "snapshot_id" in row:
                    row["snapshot_id"]=snapshots[row["snapshot_id"]]
                if table=="event_checks":
                    row["event_id"]=events[row["event_id"]]
                if table=="news" and not official_url(row["url"]):
                    raise ValueError("Invalid historical Bluepost source")
                previous_id=row.pop("id") if table=="events" else None
                added=insert_exact(target,table,row)
                if previous_id is not None:
                    events[previous_id]=target.execute("""SELECT id FROM ah_events
                        WHERE market=%s AND source_key=%s AND revision=%s""",
                        (row["market"],row["source_key"],row["revision"])).fetchone()[0]
            counts[table]+=int(added)
    return counts


def destination_market(target):
    row=target.execute("""SELECT g.realm FROM guilds g JOIN portal_config p
        ON p.name='site_guild' AND p.value=g.id WHERE g.approved=1""").fetchone()
    cfg=settings.load(target)
    if not row or row[0] not in settings.MARKETS or cfg["enabled"]:
        raise ValueError("History import requires a supported approved guild and disabled AH module")
    return "%s:%s:%s" % settings.MARKETS[row[0]][:3]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dsn-file",type=Path,required=True)
    parser.add_argument("--apply",action="store_true",help="Commit immutable history; default is read-only inventory")
    args=parser.parse_args()
    from database import application_backend,begin_raid_write,begin_consistent_read
    backend=None
    try:
        # Never pass the DSN in process arguments or exception messages.
        dsn=args.source_dsn_file.read_text(encoding="utf-8").strip()
        if not dsn:raise ValueError("Empty source DSN")
        backend=application_backend()
        with connect(dsn,connect_timeout=5) as source,backend.connect() as target:
            source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            source.execute("SET LOCAL statement_timeout='5min'")
            if args.apply:
                begin_raid_write(target)
            else:
                begin_consistent_read(target)
                target.execute("SET TRANSACTION READ ONLY")
            market=destination_market(target)
            counts=import_history(source,target,market) if args.apply else inventory(source,market)
        print(("Imported" if args.apply else "Read-only source inventory"),market)
        for table,count in counts.items():print(table,count)
        return 0
    except Exception as exc:
        # DB connection errors can embed endpoints/credentials; disclose type only.
        print("AH history import aborted:",type(exc).__name__)
        return 1
    finally:
        if backend is not None:backend.close()


if __name__=="__main__":
    raise SystemExit(main())
