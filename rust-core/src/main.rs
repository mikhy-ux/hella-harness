//! hella-core — núcleo Rust paralelo (protótipo provado, sem trocar
//! o app atual). Porte fiel de bridge_health.py (alarme Q1) +
//! leitura de status do farm/A2A por arquivos locais, sem rede e
//! sem tocar no Waydroid. Serve pra medir startup/RAM contra a
//! casca Python (261 MB RSS medidos 2026-12-21) antes de qualquer
//! migração Tauri/wry, que exige deps de build com sudo agrupado.

use std::collections::BTreeSet;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::{Duration, Instant};

const LIMIAR: u32 = 3;
const TODOS: [&str; 5] = ["composer", "mensagens", "enviar", "conversas", "voz"];

#[derive(Default)]
struct PonteDegradada {
    misses: [u32; 5],
    ativos: BTreeSet<&'static str>,
}

impl PonteDegradada {
    /// Um ciclo: probes ok por nome -> (degradados, eventos de log).
    fn ciclo(&mut self, ready: bool, ok: [bool; 5]) -> Vec<String> {
        let mut eventos = Vec::new();
        if !ready {
            return eventos;
        }
        for (i, nome) in TODOS.iter().enumerate() {
            if ok[i] {
                if self.ativos.remove(nome) {
                    eventos.push(format!("ponte recuperada: {nome}"));
                }
                self.misses[i] = 0;
            } else {
                self.misses[i] += 1;
                if self.misses[i] >= LIMIAR && self.ativos.insert(nome) {
                    eventos.push(format!(
                        "ponte degradada: {nome} (0 ha {} ciclos)",
                        self.misses[i]
                    ));
                }
            }
        }
        eventos
    }
}

fn rss_kb() -> u64 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            s.lines()
                .find(|l| l.starts_with("VmRSS:"))
                .and_then(|l| l.split_whitespace().nth(1))
                .and_then(|v| v.parse().ok())
        })
        .unwrap_or(0)
}

/// GET /health do A2A local sem token no card? Health exige Bearer;
/// aqui só testa TCP aberto (sem segredo, sem logar token).
fn a2a_porta_aberta() -> bool {
    TcpStream::connect_timeout(
        &"127.0.0.1:8317".parse().unwrap(),
        Duration::from_millis(300),
    )
    .map(|mut s| {
        let _ = s.write_all(b"GET /.well-known/agent-card.json HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n");
        let mut buf = [0u8; 64];
        s.read(&mut buf).map(|n| n > 0).unwrap_or(false)
    })
    .unwrap_or(false)
}

fn main() {
    let t0 = Instant::now();
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--selftest") {
        // Seletor renomeado: mensagens ausente 3 ciclos -> alarma 1x.
        let mut p = PonteDegradada::default();
        let mut ev = Vec::new();
        for _ in 0..5 {
            ev.extend(p.ciclo(true, [true, false, true, true, true]));
        }
        assert_eq!(ev.len(), 1, "{ev:?}");
        assert!(ev[0].contains("ponte degradada: mensagens"));
        // Recuperação limpa e loga.
        let ev = p.ciclo(true, [true; 5]);
        assert_eq!(ev, vec!["ponte recuperada: mensagens".to_string()]);
        // Login nunca alarma.
        let mut p = PonteDegradada::default();
        for _ in 0..5 {
            assert!(p.ciclo(false, [false; 5]).is_empty());
        }
        println!("selftest OK");
    }
    println!(
        "hella-core rss={}KB startup={}us a2a_porta={}",
        rss_kb(),
        t0.elapsed().as_micros(),
        if a2a_porta_aberta() { "aberta" } else { "fechada" }
    );
}
