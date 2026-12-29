// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { getRootModulePaths, isBomOrParentModule } from './pom-utils.js';

const NS = 'xmlns="http://maven.apache.org/POM/4.0.0"';

describe('getRootModulePaths', () => {
  it('returns both module paths from a POM with two modules', () => {
    const pom = `<project ${NS}><modules><module>bom/core-bom</module><module>platform-parent</module></modules></project>`;
    expect(getRootModulePaths(pom)).toEqual(['bom/core-bom', 'platform-parent']);
  });

  it('returns empty array when no modules element present', () => {
    const pom = `<project ${NS}><artifactId>engine</artifactId></project>`;
    expect(getRootModulePaths(pom)).toEqual([]);
  });

  it('returns empty array for empty modules element', () => {
    const pom = `<project ${NS}><modules></modules></project>`;
    expect(getRootModulePaths(pom)).toEqual([]);
  });

  it('trims whitespace from module paths', () => {
    const pom = `<project ${NS}><modules><module>  bom/core  </module></modules></project>`;
    expect(getRootModulePaths(pom)).toEqual(['bom/core']);
  });

  it('filters out empty module entries', () => {
    const pom = `<project ${NS}><modules><module></module><module>platform</module></modules></project>`;
    expect(getRootModulePaths(pom)).toEqual(['platform']);
  });

  it('returns empty array for malformed XML without throwing', () => {
    expect(getRootModulePaths('<project><modules><module>unclosed')).toEqual([]);
  });
});

describe('isBomOrParentModule', () => {
  it('returns true for pom packaging with dependencyManagement (BOM module)', () => {
    const pom = `<project ${NS}><packaging>pom</packaging><dependencyManagement><dependencies/></dependencyManagement></project>`;
    expect(isBomOrParentModule(pom)).toBe(true);
  });

  it('returns false for pom packaging with modules but no dependencyManagement (aggregator)', () => {
    const pom = `<project ${NS}><packaging>pom</packaging><modules><module>child</module></modules></project>`;
    expect(isBomOrParentModule(pom)).toBe(false);
  });

  it('returns true for pom packaging with no modules and no dependencyManagement (parent POM leaf)', () => {
    const pom = `<project ${NS}><packaging>pom</packaging><groupId>org.example</groupId></project>`;
    expect(isBomOrParentModule(pom)).toBe(true);
  });

  it('returns false for jar packaging with dependencyManagement', () => {
    const pom = `<project ${NS}><packaging>jar</packaging><dependencyManagement><dependencies/></dependencyManagement></project>`;
    expect(isBomOrParentModule(pom)).toBe(false);
  });

  it('returns false when packaging element is absent (defaults to jar)', () => {
    const pom = `<project ${NS}><dependencyManagement><dependencies/></dependencyManagement></project>`;
    expect(isBomOrParentModule(pom)).toBe(false);
  });

  it('returns false for malformed XML without throwing', () => {
    expect(isBomOrParentModule('<project><packaging>pom')).toBe(false);
  });
});
