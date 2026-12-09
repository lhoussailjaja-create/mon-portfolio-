import { createClient } from "npm:@supabase/supabase-js@2";

const cors = {
  "Access-Control-Allow-Origin":
    "https://lhoussailjaja-create.github.io",
  "Access-Control-Allow-Headers":
    "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

function reply(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      ...cors,
      "Content-Type": "application/json",
    },
  });
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: cors });
  }

  if (req.method !== "POST") {
    return reply({ error: "Méthode interdite" }, 405);
  }

  try {
    const url = Deno.env.get("SUPABASE_URL");
    const key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
    const admin = Deno.env.get("MARKET_ADMIN_UID");

    if (!url || !key || !admin) {
      return reply({ error: "Configuration incomplète" }, 500);
    }

    const token = req.headers.get("Authorization");

    if (!token?.startsWith("Bearer ")) {
      return reply({ error: "Connexion requise" }, 401);
    }

    const db = createClient(url, key, {
      auth: {
        persistSession: false,
        autoRefreshToken: false,
      },
    });

    const { data: auth, error: authError } =
      await db.auth.getUser(token.slice(7));

    if (authError || !auth.user) {
      return reply({ error: "Session invalide" }, 401);
    }

    if (auth.user.id !== admin) {
      return reply({ error: "Accès interdit" }, 403);
    }

    const body = await req.json();

    if (body.action === "latest") {
      const { data, error } = await db
        .from("market_quotes")
        .select("session_date")
        .order("session_date", { ascending: false })
        .limit(1);

      if (error) throw error;

      const date = data?.[0]?.session_date;

      if (!date) {
        return reply({ success: true, quotes: [] });
      }

      const result = await db
        .from("market_quotes")
        .select("*")
        .eq("session_date", date)
        .order("symbol");

      if (result.error) throw result.error;
      const symbols = [...new Set((result.data ?? [])
        .filter(q => q.source === "Wafabourse marché")
        .map(q => q.symbol))];
      const prior = new Map<string, unknown>();
      const pageSize = 500;
      for (let offset = 0; symbols.length && prior.size < symbols.length; offset += pageSize) {
        const page = await db.from("market_quotes")
          .select("symbol,session_date,price,source")
          .eq("source", "Wafabourse marché")
          .in("symbol", symbols)
          .lt("session_date", date)
          .order("session_date", { ascending: false })
          .order("symbol", { ascending: true })
          .range(offset, offset + pageSize - 1);
        if (page.error) throw page.error;
        const rows = page.data ?? [];
        for (const row of rows) {
          if (!prior.has(row.symbol)) prior.set(row.symbol, row);
        }
        if (rows.length < pageSize) break;
      }
      return reply({
        success: true,
        sessionDate: date,
        quotes: result.data,
        previousQuotes: [...prior.values()],
      });
    }

    if (body.action !== "import") {
      return reply({ error: "Action inconnue" }, 400);
    }

    const market = body.market;

    if (
      !market ||
      !Array.isArray(market.quotes) ||
      market.quotes.length < 1 ||
      market.quotes.length > 200 ||
      market.quoteType !== "closed_session_observed" ||
      market.source !== "Wafabourse marché"
    ) {
      return reply({ error: "Données invalides" }, 400);
    }

    const date = market.sessionDate;
    const captured = Date.parse(market.capturedAt);

    if (
      typeof date !== "string" ||
      !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
      !Number.isFinite(Date.parse(date)) ||
      new Date(date).toISOString().slice(0, 10) !== date ||
      !Number.isFinite(captured) ||
      captured > Date.now() + 60000 ||
      date > new Date(captured).toISOString().slice(0, 10)
    ) {
      return reply({ error: "Date invalide" }, 400);
    }

    const seen = new Set<string>();
    const rows = [];

    for (const q of market.quotes) {
      const symbol = String(q.symbol ?? "")
        .trim()
        .toUpperCase();

      if (
        !/^[A-Z0-9]{1,12}$/.test(symbol) ||
        seen.has(symbol) ||
        typeof q.price !== "number" ||
        !Number.isFinite(q.price) ||
        q.price <= 0
      ) {
        return reply({
          error: "Cours invalide ou doublon",
          symbol,
        }, 400);
      }

      seen.add(symbol);

      rows.push({
        symbol,
        session_date: date,
        price: q.price,
        variation: Number.isFinite(q.change)
          ? q.change
          : null,
        source: "Wafabourse marché",
        captured_at: new Date(captured).toISOString(),
        verified: false,
      });
    }

    const { data, error } = await db
      .from("market_quotes")
      .upsert(rows, {
        onConflict: "symbol,session_date,source",
        ignoreDuplicates: true,
      })
      .select("symbol");

    if (error) throw error;

    return reply({
      success: true,
      sessionDate: date,
      received: rows.length,
      inserted: data?.length ?? 0,
      duplicates: rows.length - (data?.length ?? 0),
      verified: false,
    });

  } catch {
    return reply({ error: "Erreur de traitement" }, 500);
  }
});