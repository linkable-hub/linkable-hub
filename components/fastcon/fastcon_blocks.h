// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// A table for lamp records that grows in small blocks. A growing std::vector needs the old and the new copy at once, in one
// piece: 11 KB for the link statistics of a 17th lamp, more than a plain ESP32 may have right after a start. Here nothing
// moves, and if there is no memory for another block, add() says so instead of restarting the bridge.
// Pure C++ (tests/fastcon/memory_test.cpp).
#include <array>
#include <cstddef>
#include <cstdlib>
#include <iterator>
#include <new>
#include <type_traits>

namespace esphome {
namespace fastcon {

template<typename T, size_t BLOCK, size_t MAX> class Blocks {
  static_assert(std::is_trivially_destructible<T>::value, "records are never destroyed one by one");
  static_assert(alignof(T) <= alignof(std::max_align_t), "malloc() aligns no further");

 public:
  Blocks() = default;
  Blocks(const Blocks &) = delete;
  Blocks &operator=(const Blocks &) = delete;
  ~Blocks() {
    for (T *block : this->blocks_)
      std::free(block);  // NOLINT
  }

  // Memory for this many records in all. False: not for all of them.
  bool reserve(size_t n) {
    while (this->capacity_ < n && this->grow_()) {
    }
    return this->capacity_ >= n;
  }
  // A new empty record at the end; nullptr if the table or the memory is full.
  T *add() {
    if (this->size_ == this->capacity_ && !this->grow_())
      return nullptr;
    return new (&(*this)[this->size_++]) T();
  }
  void clear() { this->size_ = 0; }  // keeps its memory
  size_t size() const { return this->size_; }
  size_t capacity() const { return this->capacity_; }
  T &operator[](size_t i) { return this->blocks_[i / BLOCK][i % BLOCK]; }
  const T &operator[](size_t i) const { return this->blocks_[i / BLOCK][i % BLOCK]; }

  template<typename Table, typename Value> struct Iterator {
    using iterator_category = std::forward_iterator_tag;
    using value_type = T;
    using difference_type = std::ptrdiff_t;
    using pointer = Value *;
    using reference = Value &;
    Table *table;
    size_t i;
    Value &operator*() const { return (*this->table)[this->i]; }
    Value *operator->() const { return &(*this->table)[this->i]; }
    Iterator &operator++() {
      this->i++;
      return *this;
    }
    Iterator operator++(int) { return {this->table, this->i++}; }
    bool operator==(const Iterator &o) const { return this->i == o.i; }
    bool operator!=(const Iterator &o) const { return this->i != o.i; }
  };
  Iterator<Blocks, T> begin() { return {this, 0}; }
  Iterator<Blocks, T> end() { return {this, this->size_}; }
  Iterator<const Blocks, const T> begin() const { return {this, 0}; }
  Iterator<const Blocks, const T> end() const { return {this, this->size_}; }

 protected:
  bool grow_() {
    if (this->capacity_ >= MAX)
      return false;
    void *block = std::malloc(BLOCK * sizeof(T));  // NOLINT: new would end in a restart
    if (block == nullptr)
      return false;
    this->blocks_[this->capacity_ / BLOCK] = static_cast<T *>(block);
    this->capacity_ += BLOCK;
    return true;
  }
  static_assert(MAX % BLOCK == 0, "whole blocks");
  std::array<T *, MAX / BLOCK> blocks_{};
  size_t size_{0}, capacity_{0};
};

}  // namespace fastcon
}  // namespace esphome
