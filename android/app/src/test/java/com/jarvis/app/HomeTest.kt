package com.jarvis.app

import org.junit.Assert.assertEquals
import org.junit.Test

class HomeTest {
    @Test fun onlyAComputerAtHome() {
        val meant = mapOf(
            "192.168.1.5" to "192.168.1.5:47822", " http://192.168.1.5:47822/ " to "192.168.1.5:47822", "10.0.2.2:50000" to "10.0.2.2:50000",
            "172.16.0.1" to "172.16.0.1:47822", "172.32.0.1" to null, "8.8.8.8" to null, "192.168.1.500" to null, "192.168.1.5:99999" to null,
            "https://192.168.1.5" to null, "192.168.1.5@evil.com" to null, "jarvis.example.com" to null, "" to null)
        for ((typed, address) in meant) assertEquals(typed, address, home(typed))
    }
}
