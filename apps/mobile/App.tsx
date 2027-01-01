import React, { useState } from "react";
import { SafeAreaView, View, Text, TextInput, TouchableOpacity, StyleSheet, Alert } from "react-native";
import { TaskApprovalCard } from "./components/TaskApprovalCard";

const API_BASE_URL = "http://<YOUR_LAN_IP>:8000";

export default function App() {
  const [email, setEmail] = useState("demo@example.com");
  const [jwtToken, setJwtToken] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [initialApproval, setInitialApproval] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  const startDemoTask = async () => {
    setLoading(true);
    try {
      const authRes = await fetch(`${API_BASE_URL}/v1/auth/dev-token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      if (!authRes.ok) throw new Error(`Auth failed: HTTP ${authRes.status}`);
      const { access_token } = await authRes.json();
      setJwtToken(access_token);

      const taskRes = await fetch(`${API_BASE_URL}/v1/tasks/email-draft`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${access_token}`,
        },
        body: JSON.stringify({
          to: "client@example.com",
          subject: "Project Update",
          body: "Draft ready for review.",
        }),
      });
      if (!taskRes.ok) throw new Error(`Task failed: HTTP ${taskRes.status}`);
      const data = await taskRes.json();
      setTaskId(data.task_id);
      setInitialApproval(
        data.approval_id
          ? {
              approval_id: data.approval_id,
              action_type: data.action_type,
              payload_json: data.payload_json,
              payload_hash: data.payload_hash,
            }
          : null
      );
    } catch (err: any) {
      Alert.alert("Connection Error", err.message || "Check API_BASE_URL and Docker.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <SafeAreaView style={styles.screen}>
      <Text style={styles.heading}>Muse-Style Agent Demo</Text>
      <View style={styles.controls}>
        <TextInput
          style={styles.input}
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          placeholder="demo@example.com"
          placeholderTextColor="#6b7280"
        />
        <TouchableOpacity style={styles.btn} onPress={startDemoTask} disabled={loading}>
          <Text style={styles.btnText}>{loading ? "Starting..." : "Create Gated Email Task"}</Text>
        </TouchableOpacity>
      </View>
      {jwtToken && taskId && (
        <TaskApprovalCard
          apiBaseUrl={API_BASE_URL}
          jwtToken={jwtToken}
          taskId={taskId}
          initialApproval={initialApproval}
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#0b0d10", padding: 16, gap: 16 },
  heading: { color: "#fff", fontSize: 20, fontWeight: "700", marginTop: 8 },
  controls: { gap: 10 },
  input: {
    backgroundColor: "#14161a",
    color: "#fff",
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: 8,
    borderColor: "#2d3139",
    borderWidth: 1,
  },
  btn: { backgroundColor: "#2563eb", paddingVertical: 12, borderRadius: 8, alignItems: "center" },
  btnText: { color: "#fff", fontWeight: "600", fontSize: 15 },
});
