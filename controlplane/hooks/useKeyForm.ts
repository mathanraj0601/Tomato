import { useState } from "react"
export function useKeyForm() {
  const [name, setName] = useState("")
  const [routingPolicy, setRoutingPolicy] = useState("")
  const [inr, setInr] = useState("")
  const [hourlyLimit, setHourlyLimit] = useState("")
  const [rpm, setRpm] = useState("")
  const [topic, setTopic] = useState("")
  const [topics, setTopics] = useState<string[]>([])
  const [error, setError] = useState("")
  function addTopic() {
    const value = topic.trim()
    if (!value) return
    if (topics.some((t) => t.toLowerCase() === value.toLowerCase())) {
      setError("This topic is already added.")
      return
    }
    setTopics([...topics, value])
    setTopic("")
    setError("")
  }
  return {
    name,
    setName,
    routingPolicy, setRoutingPolicy,
    inr, setInr,
    hourlyLimit,
    setHourlyLimit,
    rpm,
    setRpm,
    topic,
    setTopic,
    topics,
    setTopics,
    error,
    setError,
    addTopic,
  }
}
export type KeyForm = ReturnType<typeof useKeyForm>
