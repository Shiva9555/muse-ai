import React, { useEffect, useState } from "react";
import { View, Text, TouchableOpacity, ActivityIndicator, StyleSheet, Alert } from "react-native";
import EventSource from "react-native-sse";

type ApprovalRequest = {
  approval_id: string;
  action_type: string;
  payload_json: Record<string, any>;
  payload_hash: string;
};

type Props = {
  apiBaseUrl: string;
  jwtToken: string;
  taskId: string;
  initialApproval?: ApprovalRequest | null;
};

export function TaskApprovalCard({
  apiBaseUrl,
  jwtToken,
  taskId,
  initialApproval = null,
}: Props) {
  const [status, setStatus] = useState<string>(
    initialApproval ? "awaiting_approval" : "connecting"
  );
  const [logs, setLogs] = useState<string[]>([]);
  const [approval, setApproval] = useState<ApprovalRequest | null>(initialApproval);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const es = new EventSource(`${apiBaseUrl}/v1/tasks/${taskId}/stream`, {
      headers: { Authorization: `Bearer ${jwtToken}` },
    });

    es.addEventListener("message", (event) => {
      if (!event.data) return;
      try {
        const msg = JSON.parse(event.data);
        if (msg.event === "step_started") {
          setStatus("running");
          setLogs((prev) => [...prev, `Step ${msg.data.step}: ${msg.data.action} (${msg.data.url ?? ""})`]);
        } else if (msg.event === "approval_required") {
          setStatus("awaiting_approval");
          setApproval(msg.data as ApprovalRequest);
        } else if (msg.event === "completed") {
          setStatus("completed");
          setLogs((prev) => [...prev, `Completed: ${msg.data.title ?? "Done"}`]);
          es.close();
        } else if (msg.event === "failed") {
          setStatus("failed");
          setLogs((prev) => [...prev, `Error: ${msg.data.error}`]);
          es.close();
        }
      } catch {
        // Ignore malformed keepalive chunks
      }
    });

    es.addEventListener("error", () => {
      setStatus((prev) => (prev === "completed" ? prev : "disconnected"));
    });

    return () => es.close();
  }, [apiBaseUrl, jwtToken, taskId]);

  const handleDecision = async (decision: "approve" | "reject") => {
    if (!approval) return;
    setSubmitting(true);
    try {
      const endpoint =
        decision === "approve"
          ? `${apiBaseUrl}/v1/approvals/${approval.approval_id}/approve`
          : `${apiBaseUrl}/v1/approvals/${approval.approval_id}/reject`;

      const res = await fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${jwtToken}`,
        },
        body:
          decision === "approve"
            ? JSON.stringify({ payload_hash: approval.payload_hash })
            : undefined,
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        Alert.alert("Action blocked", err.detail || `HTTP ${res.status}`);
        return;
      }

      setApproval(null);
      setStatus(decision === "approve" ? "queued" : "rejected");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <View style={styles.card}>
      <Text style={styles.title}>Task {taskId.slice(0, 8)} • {status.toUpperCase()}</Text>
      <View style={styles.logBox}>
        {logs.length === 0 ? (
          <Text style={styles.muted}>Waiting for agent events...</Text>
        ) : (
          logs.map((line, i) => (
            <Text key={i} style={styles.logText}>{line}</Text>
          ))
        )}
      </View>
      {approval && (
        <View style={styles.approvalBox}>
          <Text style={styles.approvalTitle}>Approval Required: {approval.action_type}</Text>
          <Text style={styles.payloadText}>{JSON.stringify(approval.payload_json, null, 2)}</Text>
          <Text style={styles.hashText}>SHA-256: {approval.payload_hash.slice(0, 16)}…</Text>
          <View style={styles.row}>
            <TouchableOpacity style={[styles.btn, styles.rejectBtn]} disabled={submitting} onPress={() => handleDecision("reject")}>
              <Text style={styles.btnText}>Reject</Text>
            </TouchableOpacity>
            <TouchableOpacity style={[styles.btn, styles.approveBtn]} disabled={submitting} onPress={() => handleDecision("approve")}>
              {submitting ? <ActivityIndicator color="#fff" /> : <Text style={styles.btnText}>Approve</Text>}
            </TouchableOpacity>
          </View>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { padding: 16, borderRadius: 12, backgroundColor: "#14161a", gap: 12 },
  title: { color: "#fff", fontSize: 15, fontWeight: "700" },
  logBox: { backgroundColor: "#1e2128", padding: 10, borderRadius: 8, gap: 4 },
  logText: { color: "#d1d5db", fontSize: 12, fontFamily: "monospace" },
  muted: { color: "#6b7280", fontSize: 12 },
  approvalBox: { backgroundColor: "#241d15", borderColor: "#f59e0b", borderWidth: 1, padding: 12, borderRadius: 10, gap: 8 },
  approvalTitle: { color: "#fbbf24", fontSize: 14, fontWeight: "700" },
  payloadText: { color: "#f3f4f6", fontSize: 12, fontFamily: "monospace" },
  hashText: { color: "#9ca3af", fontSize: 11, fontFamily: "monospace" },
  row: { flexDirection: "row", gap: 10, marginTop: 4 },
  btn: { flex: 1, paddingVertical: 10, borderRadius: 8, alignItems: "center" },
  rejectBtn: { backgroundColor: "#374151" },
  approveBtn: { backgroundColor: "#16a34a" },
  btnText: { color: "#fff", fontWeight: "600", fontSize: 14 },
});
