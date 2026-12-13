package io.github.mumu12641.dolphin.service

import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class BookingServiceTest {
    private fun findPythonExecutable(): File {
        val bundled = File("build/generated/appResources/windows-x64/booking/python/python.exe").canonicalFile
        if (bundled.isFile) return bundled
        val path = System.getenv("PATH").orEmpty()
        for (entry in path.split(File.pathSeparatorChar)) {
            if (entry.isBlank()) continue
            for (name in listOf("python.exe", "python3", "python")) {
                val candidate = File(entry, name)
                if (candidate.isFile) return candidate
            }
        }
        error("No Python executable found for BookingServiceTest")
    }

    @Test
    fun runsPreflightBeforeBookingAndStopsWhenPreflightFails() = runBlocking {
        val root = Files.createTempDirectory("dolphin-service-fail-").toFile()
        val marker = File(root, "booking-ran.txt")
        val preflight = File(root, "preflight.py").apply {
            writeText(
                """
                import json, sys
                creds = json.loads(sys.stdin.readline())
                print("PREFLIGHT:" + creds["username"], flush=True)
                raise SystemExit(1)
                """.trimIndent(),
                Charsets.UTF_8
            )
        }
        val mainScript = File(root, "main.py").apply {
            writeText(
                """
                from pathlib import Path
                Path(${marker.absolutePath.replace("\\", "\\\\").let { "\"$it\"" }}).write_text("ran", encoding="utf-8")
                """.trimIndent(),
                Charsets.UTF_8
            )
        }
        try {
            val runtime = BookingRuntime(root, findPythonExecutable(), mainScript, preflight)
            val events = BookingService.start(
                venueId = "69",
                startTime = "18:00:00",
                priorityList = "296",
                username = "M202474221",
                password = "secret-password",
                scheduleTime = "08:00:03",
                runtimeProvider = { runtime }
            ).toList()

            assertFalse(marker.exists(), "main.py must not run when preflight fails")
            assertEquals(BookingEvent.Finished(BookingOutcome.FAILED), events.last())
            val messages = events.filterIsInstance<BookingEvent.Message>().map { it.entry.message }
            assertTrue(messages.any { "PREFLIGHT:M202474221" in it })
            assertTrue(messages.any { "预检测试未通过" in it })
            assertTrue(messages.none { "secret-password" in it })
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun runsBookingAfterPreflightSucceedsAndPassesCredentialsViaStdin() = runBlocking {
        val root = Files.createTempDirectory("dolphin-service-ok-").toFile()
        val orderLog = File(root, "order.txt")
        val escapedOrderLog = orderLog.absolutePath.replace("\\", "\\\\")
        val preflight = File(root, "preflight.py").apply {
            writeText(
                """
                import json, sys
                from pathlib import Path
                creds = json.loads(sys.stdin.readline())
                with Path("$escapedOrderLog").open("a", encoding="utf-8") as f:
                    f.write("preflight:" + creds["username"] + "\n")
                print("OK", flush=True)
                """.trimIndent(),
                Charsets.UTF_8
            )
        }
        val mainScript = File(root, "main.py").apply {
            writeText(
                """
                import json, sys
                from pathlib import Path
                creds = json.loads(sys.stdin.readline())
                with Path("$escapedOrderLog").open("a", encoding="utf-8") as f:
                    f.write("main:" + creds["username"] + ":" + " ".join(sys.argv[1:]) + "\n")
                print("BOOKING_DONE", flush=True)
                """.trimIndent(),
                Charsets.UTF_8
            )
        }
        try {
            val runtime = BookingRuntime(root, findPythonExecutable(), mainScript, preflight)
            val events = BookingService.start(
                venueId = "69",
                startTime = "18:00:00",
                priorityList = "296,295",
                username = "M202474221",
                password = "secret-password",
                scheduleTime = "08:00:03",
                runtimeProvider = { runtime }
            ).toList()

            assertEquals(BookingEvent.Finished(BookingOutcome.SUCCESS), events.last())
            val recorded = orderLog.readLines(Charsets.UTF_8)
            assertEquals(2, recorded.size)
            assertEquals("preflight:M202474221", recorded[0])
            assertTrue(recorded[1].startsWith("main:M202474221:--cdbh 69"))
            val messages = events.filterIsInstance<BookingEvent.Message>().map { it.entry.message }
            assertTrue(messages.any { "预检测试全部通过" in it })
            assertTrue(messages.any { "BOOKING_DONE" in it })
        } finally {
            root.deleteRecursively()
        }
    }
}
