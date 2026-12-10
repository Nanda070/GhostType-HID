#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <esp_heap_caps.h>

// Custom ArduinoJson v7 allocator backed by ESP32-S3 OPI PSRAM (with internal heap fallback).
struct SpiRamAllocator : ArduinoJson::Allocator {
    void* allocate(size_t size) override {
        void* ptr = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!ptr) {
            ptr = malloc(size);
        }
        return ptr;
    }

    void deallocate(void* ptr) override {
        heap_caps_free(ptr);
    }

    void* reallocate(void* ptr, size_t newSize) override {
        void* resized = heap_caps_realloc(ptr, newSize, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!resized && newSize > 0) {
            resized = realloc(ptr, newSize);
        }
        return resized;
    }
};

extern SpiRamAllocator spiRamAllocator;
