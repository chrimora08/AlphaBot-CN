import os
import socket
import sqlite3
import threading

from libreria import AlphaBot

# --- Parametri ---
HOST = "0.0.0.0"      # ascolta su tutte le interfacce della Raspberry
PORT = 5000
TIMEOUT = 1.0         # secondi senza messaggi (nemmeno PING) -> il robot si ferma
TIMEOUT_LOGIN = 60.0  # secondi di inattivita' massima durante il login
STEP_VELOCITA = 10

# Il database sta nella stessa cartella dello script, da qualunque cartella lo lanci
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Users.db")


# --- Login ---

def verifica_credenziali(utente, password):
    """True se utente e password (case sensitive) sono nella tabella Login."""
    try:
        db = sqlite3.connect(DB_PATH)
        try:
            cur = db.execute(
                "SELECT 1 FROM Login WHERE NomeUtente = ? AND Password = ?",
                (utente, password))
            return cur.fetchone() is not None
        finally:
            db.close()
    except sqlite3.Error as errore:
        print(f"Errore database: {errore}")
        return False


def fai_login(conn):
    """Gestisce la fase di login. Tentativi illimitati.
    Restituisce (utente, buffer_residuo), oppure (None, "") se il client
    si disconnette, scrive EXIT o resta fermo troppo a lungo."""
    conn.settimeout(TIMEOUT_LOGIN)
    buffer = ""

    while True:
        while "\n" not in buffer:
            try:
                dati = conn.recv(1024)
            except (socket.timeout, ConnectionError, OSError):
                return None, ""
            if not dati:
                return None, ""
            buffer += dati.decode(errors="ignore")

        riga, buffer = buffer.split("\n", 1)
        riga = riga.rstrip("\r")

        comando, _, resto = riga.partition(" ")
        if comando.upper() == "EXIT":
            return None, ""

        # Formato: LOGIN utente;password
        if comando.upper() == "LOGIN" and ";" in resto:
            utente, password = resto.split(";", 1)
            if verifica_credenziali(utente, password):
                conn.sendall(b"LOGIN OK\n")
                return utente, buffer
            print(f"Login fallito per l'utente '{utente}'")

        conn.sendall(b"LOGIN FALLITO\n")


# --- Guida del robot ---

def applica(robot, premuti):
    """Muove il robot in base all'ultimo tasto ancora premuto."""
    if not premuti:
        robot.stop()
        return

    azioni = {
        "w": robot.forward,
        "s": robot.backward,
        "a": robot.left,
        "d": robot.right,
    }
    azioni[premuti[-1]]()


def gestisci_client(conn, robot, buffer=""):
    conn.settimeout(TIMEOUT)
    premuti = []      # tasti attualmente premuti, in ordine di pressione

    while True:
        # Elabora tutte le righe complete gia' nel buffer
        while "\n" in buffer:
            riga, buffer = buffer.split("\n", 1)
            parti = riga.strip().split()
            if not parti:
                continue

            comando = parti[0].upper()
            arg = parti[1].lower() if len(parti) > 1 else ""

            if comando == "DOWN" and arg in ("w", "a", "s", "d"):
                if arg in premuti:
                    premuti.remove(arg)
                premuti.append(arg)
                applica(robot, premuti)

            elif comando == "UP" and arg in premuti:
                premuti.remove(arg)
                applica(robot, premuti)

            elif comando == "MODE":
                # Modalita' assoluta: "lenta", "normale" o "veloce"
                if arg in AlphaBot.MODALITA:
                    robot.set_mode(arg)
                    print(f"Modalita': {arg} ({robot.speed}%)")

            elif comando == "SPEED":
                # Compatibilita' con il vecchio client_wasd.py
                if arg == "+":
                    robot.increase_speed(STEP_VELOCITA)
                elif arg == "-":
                    robot.decrease_speed(STEP_VELOCITA)
                print(f"Velocita': {robot.speed}%")

            # PING: serve solo a tenere vivo il timeout, non fa nulla

        try:
            dati = conn.recv(1024)
        except socket.timeout:
            # Nessun segnale dal client: per sicurezza ferma il robot
            premuti.clear()
            robot.stop()
            continue
        except ConnectionError:
            break

        if not dati:      # il client ha chiuso la connessione
            break

        buffer += dati.decode(errors="ignore")

    premuti.clear()
    robot.stop()


def main():
    robot = AlphaBot()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, PORT))
    server.listen(1)
    print(f"In ascolto sulla porta {PORT}... (Ctrl+C per uscire)")

    try:
        while True:
            conn, indirizzo = server.accept()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"Client connesso: {indirizzo[0]}")

            try:
                # Finche' non c'e' il login il robot non riceve nessun comando
                utente, buffer = fai_login(conn)
                if utente is None:
                    print("Login non completato, connessione chiusa.")
                    continue
                print(f"Login riuscito: {utente}")

                robot.set_mode("normale")   # ogni nuova sessione riparte da "normale"

                # Avvisa il client quando scatta lo stop per ostacolo / via libera.
                # Viene chiamata anche dal thread dei sensori, quindi serve un lock.
                lock_invio = threading.Lock()

                def segnala(messaggio, conn=conn, lock_invio=lock_invio):
                    print(f"Evento: {messaggio}")
                    try:
                        with lock_invio:
                            conn.sendall((messaggio + "\n").encode())
                    except OSError:
                        pass

                robot.on_evento = segnala
                gestisci_client(conn, robot, buffer)
            finally:
                robot.on_evento = None
                robot.stop()
                conn.close()
                print("Client disconnesso, robot fermo.")
    except KeyboardInterrupt:
        print("\nChiusura...")
    finally:
        server.close()
        robot.cleanup()


if __name__ == "__main__":
    main()
