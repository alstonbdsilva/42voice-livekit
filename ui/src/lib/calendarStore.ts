import fs from "fs";
import path from "path";

export interface Appointment {
  id: number;
  appointment_uuid: string;
  confirmation_id: string;
  caller_name: string;
  caller_phone?: string | null;
  caller_email?: string | null;
  agent_name?: string;
  title?: string;
  date: string; // YYYY-MM-DD
  time: string; // HH:MM or 11:00 AM
  duration: number;
  status: "confirmed" | "completed" | "cancelled" | "pending";
  notes?: string | null;
  source: string;
  created_at: string;
  updated_at: string;
}

const DB_FILE = path.join("/tmp", "calendar_appointments.json");

function readStore(): Appointment[] {
  try {
    if (fs.existsSync(DB_FILE)) {
      const data = fs.readFileSync(DB_FILE, "utf-8");
      return JSON.parse(data);
    }
  } catch (e) {
    console.error("Error reading calendar store file:", e);
  }
  return [];
}

function writeStore(appointments: Appointment[]): void {
  try {
    fs.writeFileSync(DB_FILE, JSON.stringify(appointments, null, 2), "utf-8");
  } catch (e) {
    console.error("Error writing calendar store file:", e);
  }
}

export function getAllAppointments(date?: string, status?: string): Appointment[] {
  let list = readStore();
  if (date) {
    list = list.filter((a) => a.date === date);
  }
  if (status && status !== "all") {
    list = list.filter((a) => a.status === status);
  }
  // Sort descending by date, ascending by time
  return list.sort((a, b) => {
    if (a.date !== b.date) return b.date.localeCompare(a.date);
    return a.time.localeCompare(b.time);
  });
}

export function createAppointment(data: {
  caller_name: string;
  date: string;
  time: string;
  caller_phone?: string | null;
  caller_email?: string | null;
  agent_name?: string;
  title?: string;
  duration?: number;
  status?: "confirmed" | "completed" | "cancelled" | "pending";
  notes?: string | null;
  source?: string;
  confirmation_id?: string;
}): Appointment {
  const list = readStore();
  const id = list.length > 0 ? Math.max(...list.map((a) => a.id || 0)) + 1 : 1;
  const uuid = `apt-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
  const confirmationId =
    data.confirmation_id ||
    `APT-${Math.floor(100000 + Math.random() * 900000)}`;

  const newApt: Appointment = {
    id,
    appointment_uuid: uuid,
    confirmation_id: confirmationId,
    caller_name: data.caller_name || "Caller",
    caller_phone: data.caller_phone || null,
    caller_email: data.caller_email || null,
    agent_name: data.agent_name || "Voice Agent",
    title: data.title || `Appointment with ${data.caller_name || "Caller"}`,
    date: data.date,
    time: data.time || "11:00 AM",
    duration: data.duration || 30,
    status: data.status || "confirmed",
    notes: data.notes || null,
    source: data.source || "Voice Agent",
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

  list.push(newApt);
  writeStore(list);
  return newApt;
}

export function updateAppointment(
  uuid: string,
  updates: Partial<Appointment>
): Appointment | null {
  const list = readStore();
  const index = list.findIndex((a) => a.appointment_uuid === uuid);
  if (index === -1) return null;

  const updated: Appointment = {
    ...list[index],
    ...updates,
    updated_at: new Date().toISOString(),
  };

  list[index] = updated;
  writeStore(list);
  return updated;
}

export function deleteAppointment(uuid: string): boolean {
  const list = readStore();
  const filtered = list.filter((a) => a.appointment_uuid !== uuid);
  if (filtered.length === list.length) return false;

  writeStore(filtered);
  return true;
}
